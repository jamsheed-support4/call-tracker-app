"""Merge the WhatsApp duplicate calls already in the database.

Up to app v1.3.1 an answered WhatsApp call whose contact name had "/" in it
was stored twice: the notification call (no recording, "Pending") and a
Cube-only fallback call (direction "unknown") with the recording. /calls/batch
merges new pairs itself since migration 0006; this script finds and merges the
pairs stored before that, with exactly the same rules
(app/services/whatsapp_merge.py):

- same device row, contact names equal ignoring symbols/case (or the same
  number), Cube file starting 15 s before to 2 min after the call;
- notification call answered and without a recording -> MERGE: the
  notification call keeps its type/direction/duration and gets the recording;
  the Cube row is deleted and its key kept as an alias (an old app can still
  upload under it);
- only unanswered notification calls match (missed or 0 s) -> the Cube file
  is ringing: DROP (deleted with its recording, also from storage), if it is
  at most 90 s long; a longer one -> KEEP (undecided: long Cube recording on
  unanswered call);
- an empty Cube file (0 s, or rec=not_needed) is never merged: matching any
  notification call -> DROP; of several files matching one answered call,
  the one with a recording, longest first, is merged;
- the matching answered notification calls all already have a recording ->
  KEEP: undecidable, nothing changed; check these by hand;
- a Cube call matching no notification call, shorter than 5 s -> DROP
  (an attempt that never connected); a longer one stays as it is.

A Cube file only matches a call it starts at most 15 s before and at most
2 min after.

Dry run by default: prints every pair per agent and changes nothing.
--apply makes the changes, one transaction per device row, after you type the
database host to confirm (--yes skips that). Back up the database first.

Uses DATABASE_URL (or .env) like the app, and needs migration 0006 applied.

    # from call-tracker-backend/
    python scripts/merge_whatsapp_duplicates.py                 # dry run
    python scripts/merge_whatsapp_duplicates.py --agent-email a@x.com
    python scripts/merge_whatsapp_duplicates.py --apply
"""
import argparse
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import inspect  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app import models  # noqa: E402
from app.core.constants import IST, is_cube_only_sql  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.services import whatsapp_merge  # noqa: E402


def _when(t) -> str:
    return t.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S") if t else "?"


def _line(label: str, c: models.Call) -> str:
    return (f"    {label:<12} {_when(c.started_at)}  {c.direction or '':<8} {c.duration_sec or 0:>5}s  "
            f"rec={c.recording_status or '-':<10} {c.contact_name!r}  [{c.id}]")


def _devices_with_cube_calls(db, agent_email):
    q = (
        db.query(models.Device.id, models.User.name, models.User.email)
        .join(models.User, models.User.id == models.Device.user_id)
        .filter(models.Device.id.in_(
            db.query(models.Call.device_id).filter(
                is_cube_only_sql(models.Call.channel, models.Call.source, models.Call.direction))))
    )
    if agent_email:
        q = q.filter(models.User.email == agent_email.strip().lower())
    return q.order_by(models.User.name, models.User.email, models.Device.registered_at).all()


def run(apply: bool, agent_email=None, out=print) -> Counter:
    """Find (and with apply=True carry out) every pair. Returns counts by action."""
    totals: Counter = Counter()
    db = SessionLocal()
    try:
        by_agent = defaultdict(list)
        for device_id, name, email in _devices_with_cube_calls(db, agent_email):
            by_agent[(name, email)].append(device_id)
        for (name, email), device_ids in by_agent.items():
            printed_agent = False
            for device_id in device_ids:
                pairs, stale = whatsapp_merge.reconcile_device(db, device_id, apply=False)
                if not pairs:
                    continue
                if not printed_agent:
                    out(f"\n{name} <{email}>")
                    printed_agent = True
                out(f"  device {device_id}")
                for p in pairs:
                    why = whatsapp_merge.REASON_TEXT.get(p.reason, p.reason)
                    out(f"  {p.action.upper()}" + (f" ({why})" if why else ""))
                    if p.notification is not None:
                        out(_line("notification", p.notification))
                    else:
                        out("    notification (none: short Cube file matching no call)")
                    out(_line("cube", p.cube))
                if apply:
                    # Found again under row locks, so the changes match what was printed
                    # unless a phone synced in between (then the newer state wins).
                    pairs, stale = whatsapp_merge.reconcile_device(db, device_id, apply=True)
                    db.commit()
                    whatsapp_merge.delete_stored(stale)
                totals.update(p.action for p in pairs)
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
    return totals


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    parser.add_argument("--yes", action="store_true", help="with --apply: don't ask to confirm the host")
    parser.add_argument("--agent-email", help="only this agent")
    args = parser.parse_args()

    host = make_url(str(engine.url)).host or "?"
    if not inspect(engine).has_table("call_key_aliases"):
        sys.exit(f"Database on {host} has no call_key_aliases table: apply migration 0006 first "
                 "(deploy this branch, or alembic upgrade head).")
    print(f"Database host: {host}")
    print("Mode: APPLY" if args.apply else "Mode: dry run (nothing is changed; --apply to merge)")
    if args.apply and not args.yes:
        typed = input(f"Back up first. Type the host ({host}) to merge for real: ").strip()
        if typed != host:
            sys.exit("Host not confirmed; nothing changed.")

    totals = run(args.apply, args.agent_email)
    verb = "Done" if args.apply else "Would do"
    print(f"\n{verb}: {totals[whatsapp_merge.MERGE]} merge(s), {totals[whatsapp_merge.DROP]} drop(s) "
          f"of ringing / empty / short unmatched Cube files; {totals[whatsapp_merge.KEEP]} undecided, "
          "left as they are (answered call already has a recording, or long Cube recording on "
          "an unanswered call: check by hand).")


if __name__ == "__main__":
    main()
