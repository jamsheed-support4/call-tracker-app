"""Privacy cleanup of WhatsApp Cube recordings (room audio kept after a call ended).

Cube ACR sometimes keeps recording after a WhatsApp call ends, so the upload
holds room audio. The last cleanup (merge_whatsapp_duplicates.py) ran without
storage credentials: whatsapp_merge.delete_stored() only logs a failed delete,
so the dropped calls' audio is still in the bucket. This script never swallows
a storage error.

Modes (exactly one), each a dry run unless --apply:

  --call      One WhatsApp call, found by --agent (part of the agent's name),
              --at ("YYYY-MM-DD HH:MM", India time; ±45 min), --duration (seconds,
              ±120) and optionally --number (its digits must appear in the call's
              number or contact name). Exactly one call must match, and it must be
              a Cube-only row (source 'cube', direction 'unknown'). --apply deletes
              every stored object for it (<call id>.*), then its recording row and
              the call row (or, with --keep-row, keeps the row as recording_status
              'not_needed', so a resend from the phone is a no-op).
  --audit     All agents: (a) Cube-only WhatsApp rows (source 'cube', direction
              'unknown') that still have audio; (b) WhatsApp recordings more than
              60 s longer than the call; (c) WhatsApp recordings over 30 min;
              (d) WhatsApp recordings on a missed/unanswered call (the row, or a
              Cube-only row whose matching notifications were all unanswered).
              Audio length is not stored, so it is read from each file's header
              (ffmpeg over a short-lived signed URL). --apply deletes the audio of
              (a) only and sets their recording_status to 'not_needed' (so the
              phone is never asked for it again); (b)/(c)/(d) are only listed.
  --orphans   Bucket objects that no recordings row points at. --apply deletes
              them. Never deleted: objects of an existing phone call, and objects
              changed in the last hour (an upload stores the file before the DB
              commit, so a young orphan may be an upload in flight).
  --trim      (b)/(c) recordings (or just --call-id <id>): keep 0 s .. duration_sec
              + 30 s, re-encoded as <call id>.m4a (AAC 64k mono, as uploads are).
              The new object is uploaded and confirmed (size + length) before the
              recordings row points at it; the old object is deleted only after
              that. An .m4a original is overwritten in place (S3 PUT is atomic).
  --strip ID  (repeatable) Delete the audio of these Cube-only WhatsApp calls and
              keep each row as 'not_needed'. Any id that isn't a Cube-only WhatsApp
              row with audio refuses the whole run.
  --url ID    Read only: a 10-min signed URL for a WhatsApp call's recording
              (repeatable), to listen before deciding.

Phone (cellular) recordings are never touched: every delete checks the call's
channel is 'whatsapp'.

Storage credentials come from call-tracker-backend/.env (loaded here, since the
app's S3Storage reads os.environ); any missing S3_* var stops the script. A dry
run's DB transaction is READ ONLY. --apply asks you to type the DB host (--yes
skips that) and logs every deletion to logs/privacy_cleanup_<date>.log.

    python scripts/privacy_cleanup_whatsapp.py --call --agent <name> --at "<YYYY-MM-DD HH:MM>" \\
        --duration <sec> [--number <digits>] [--apply --keep-row]
    python scripts/privacy_cleanup_whatsapp.py --audit
    python scripts/privacy_cleanup_whatsapp.py --orphans [--apply]
    python scripts/privacy_cleanup_whatsapp.py --trim [--call-id <id>] [--apply]
    python scripts/privacy_cleanup_whatsapp.py --strip <id> [--strip <id2>] [--apply]
    python scripts/privacy_cleanup_whatsapp.py --url <id> [--url <id2>]
"""
import argparse
import logging
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # contact names hold emoji

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

from dotenv import load_dotenv  # noqa: E402

# Before any app import: S3Storage.from_env() reads os.environ, which pydantic's
# env_file never fills. Real env vars win over .env.
load_dotenv(os.path.join(BACKEND_DIR, ".env"), override=False)

S3_VARS = ["S3_ENDPOINT_URL", "S3_REGION", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY", "S3_BUCKET"]
_missing = [k for k in S3_VARS if not os.getenv(k)]
if _missing:
    sys.exit(f"FATAL: storage credentials missing: {', '.join(_missing)}. Set them in "
             f"{os.path.join(BACKEND_DIR, '.env')} or the environment. Nothing was done.")
if os.getenv("STORAGE_BACKEND", "s3") != "s3":
    sys.exit(f"FATAL: STORAGE_BACKEND={os.getenv('STORAGE_BACKEND')!r}; this script only works on S3.")

from botocore.exceptions import BotoCoreError, ClientError  # noqa: E402
from sqlalchemy import func, or_, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app import models  # noqa: E402
from app.core.constants import CHANNEL_WHATSAPP, IST  # noqa: E402
from app.core.contact_names import same_contact_name  # noqa: E402
from app.services import audio_convert, whatsapp_merge  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.storage.s3 import S3Storage  # noqa: E402

# --call matching (the target itself comes from --agent / --at / --duration / --number)
CALL_WINDOW = timedelta(minutes=45)
CALL_DURATION_TOLERANCE = 120

# --audit thresholds
AUDIO_OVER_CALL_SEC = 60
LONG_AUDIO_SEC = 30 * 60
PROBE_WORKERS = 8

# --trim: keep this much after the call's duration (the Cube file starts <= 15 s
# before the call).
TRIM_MARGIN_SEC = 30
URL_EXPIRES_SEC = 600

ORPHAN_MIN_AGE = timedelta(hours=1)
NOT_NEEDED = "not_needed"

dlog = logging.getLogger("privacy_cleanup")


class StorageError(RuntimeError):
    """A storage call failed. Always fatal: never leave the user thinking audio is gone."""


# ---------- setup ----------

def open_storage() -> S3Storage:
    st = S3Storage.from_env()
    try:
        st.client().head_bucket(Bucket=st.bucket)
    except (ClientError, BotoCoreError) as e:
        sys.exit(f"FATAL: cannot reach bucket {st.bucket!r}: {e}. Nothing was done.")
    return st


def open_db(apply: bool):
    db = SessionLocal()
    if not apply:
        db.execute(text("SET TRANSACTION READ ONLY"))
        assert db.execute(text("SHOW transaction_read_only")).scalar() == "on"
    return db


def setup_deletion_log() -> str:
    log_dir = os.path.join(BACKEND_DIR, "logs")
    os.makedirs(log_dir, exist_ok=True)
    path = os.path.join(log_dir, f"privacy_cleanup_{datetime.now(IST):%Y-%m-%d}.log")
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    dlog.addHandler(handler)
    dlog.setLevel(logging.INFO)
    return path


# ---------- storage helpers ----------

def objects_for_call(st: S3Storage, call_id: str) -> list[dict]:
    """Every object named after the call (<call id>.m4a, .amr, .mp3, ...)."""
    out = []
    try:
        for page in st.client().get_paginator("list_objects_v2").paginate(Bucket=st.bucket, Prefix=call_id):
            out.extend(o for o in page.get("Contents", []) if o["Key"].startswith(call_id + "."))
    except (ClientError, BotoCoreError) as e:
        raise StorageError(f"listing objects for call {call_id}: {e}") from e
    return out


def all_objects(st: S3Storage) -> list[dict]:
    out = []
    try:
        for page in st.client().get_paginator("list_objects_v2").paginate(Bucket=st.bucket):
            out.extend(page.get("Contents", []))
    except (ClientError, BotoCoreError) as e:
        raise StorageError(f"listing the bucket: {e}") from e
    return out


def delete_object(st: S3Storage, key: str, why: str) -> None:
    """Delete and verify it is gone; raise on any failure."""
    try:
        st.delete(key)
        still_there = st.exists(key)
    except (ClientError, BotoCoreError) as e:
        dlog.error("FAILED deleting %s (%s): %s", key, why, e)
        raise StorageError(f"deleting {key}: {e}") from e
    if still_there:
        dlog.error("FAILED deleting %s (%s): still exists after delete", key, why)
        raise StorageError(f"{key} still exists after delete")
    dlog.info("DELETED object %s (%s)", key, why)


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)")


def probe_seconds(st: S3Storage, key: str):
    """The audio length from the file's header, or None if it can't be read."""
    import imageio_ffmpeg
    url = st.presigned_url(key, 600)
    try:
        r = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", url],
                           capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return None
    m = _DURATION_RE.search(r.stderr)
    if not m:
        return None
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


# ---------- formatting ----------

def ist(t) -> str:
    return t.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST") if t else "?"


def mmss(sec) -> str:
    if sec is None:
        return "?"
    sec = int(round(sec))
    return f"{sec}s ({sec // 60}:{sec % 60:02d})"


def digits(s) -> str:
    return re.sub(r"\D", "", s or "")


def agent_names(db) -> dict:
    return dict(db.query(models.User.id, models.User.name).all())


# ---------- --call ----------

def mode_call(db, st, apply: bool, keep_row: bool, target) -> None:
    names = agent_names(db)
    want_agent = target.agent.strip().lower()
    want_digits = digits(target.number)
    lo, hi = target.at - CALL_WINDOW, target.at + CALL_WINDOW
    print(f"Looking for: agent ~{target.agent!r}, WhatsApp, started {ist(lo)} .. {ist(hi)}, "
          f"duration {target.duration}±{CALL_DURATION_TOLERANCE}s"
          + (f", number digits {want_digits}" if want_digits else "") + "\n")

    # Broad net: every WhatsApp call in the window, plus that number on that day.
    window = models.Call.started_at.between(lo, hi)
    if want_digits:
        day_lo = target.at.replace(hour=0, minute=0, second=0, microsecond=0)
        day_hi = day_lo + timedelta(days=1)
        window = or_(window, models.Call.started_at.between(day_lo, day_hi)
                     & or_(func.regexp_replace(func.coalesce(models.Call.phone_number, ""), r"\D", "", "g")
                           .contains(want_digits),
                           func.regexp_replace(func.coalesce(models.Call.contact_name, ""), r"\D", "", "g")
                           .contains(want_digits)))
    rows = (db.query(models.Call).filter(models.Call.channel == CHANNEL_WHATSAPP, window)
            .order_by(models.Call.started_at).all())

    matches = []
    print(f"WhatsApp calls in the window{' or with that number that day' if want_digits else ''}: "
          f"{len(rows)}; shown: those matching the agent, the number or the duration "
          "(>> = agent, time, duration and number all match)")
    for c in rows:
        agent = names.get(c.user_id, "?")
        num_ok = bool(want_digits) and (want_digits in digits(c.phone_number)
                                        or want_digits in digits(c.contact_name))
        agent_ok = want_agent in agent.lower()
        dur_ok = abs((c.duration_sec or 0) - target.duration) <= CALL_DURATION_TOLERANCE
        is_match = (agent_ok and dur_ok and c.started_at and lo <= c.started_at <= hi
                    and (num_ok or not want_digits))
        if not (agent_ok or num_ok or dur_ok):
            continue
        if is_match:
            matches.append(c)
        print(f"  {'>>' if is_match else '  '} {c.id}  {ist(c.started_at)}  {agent:<14} "
              f"src={c.source or '-':<12} dir={c.direction or '-':<8} {mmss(c.duration_sec):<16} "
              f"rec={c.recording_status or '-':<10} number={'yes' if num_ok else 'no '} "
              f"contact={c.contact_name!r} phone={c.phone_number!r}")

    if len(matches) != 1:
        print(f"\nREFUSED: {len(matches)} calls match (need exactly 1). Nothing changed.")
        return
    c = matches[0]
    rec = db.query(models.Recording).filter(models.Recording.call_id == c.id).first()
    objs = objects_for_call(st, c.id)
    aliases = db.query(models.CallKeyAlias).filter(models.CallKeyAlias.call_id == c.id).all()

    print(f"\nTarget call")
    print(f"  id               {c.id}")
    print(f"  agent            {names.get(c.user_id, '?')} (user {c.user_id})")
    print(f"  device           {c.device_id}")
    print(f"  started          {ist(c.started_at)}")
    print(f"  channel/source   {c.channel} / {c.source}")
    print(f"  type (direction) {c.direction}")
    print(f"  duration         {mmss(c.duration_sec)}")
    print(f"  contact / phone  {c.contact_name!r} / {c.phone_number!r}")
    print(f"  client_call_id   {c.client_call_id}  client_key {c.client_key}")
    print(f"  recording_status {c.recording_status}")
    if rec:
        print(f"  recordings row   {rec.id}: storage_key={rec.storage_key!r} size={rec.size_bytes} "
              f"mime={rec.mime_type} uploaded {ist(rec.uploaded_at)}")
    else:
        print("  recordings row   none")
    print(f"  stored objects   {len(objs)}")
    for o in objs:
        length = probe_seconds(st, o["Key"])
        print(f"    {o['Key']}  {o['Size']:,} B  modified {ist(o['LastModified'])}  audio {mmss(length)}")
    if rec and rec.storage_key and rec.storage_key not in {o["Key"] for o in objs}:
        print(f"    (!) the DB key {rec.storage_key} is not in the bucket")
    print(f"  aliases to it    {len(aliases)}")

    problems = []
    if c.channel != CHANNEL_WHATSAPP:
        problems.append(f"channel is {c.channel!r}")
    if c.source != "cube":
        problems.append(f"source is {c.source!r}, not 'cube' (not a Cube-only row)")
    if (c.direction or "").strip().lower() != "unknown":
        problems.append(f"direction is {c.direction!r}, not 'unknown'")
    if aliases:
        problems.append(f"{len(aliases)} call_key_aliases point at it (a merged call)")
    if problems:
        print("\nREFUSED for --apply: " + "; ".join(problems) + ". Nothing changed.")
        return

    plan = ([f"delete object {o['Key']}" for o in objs]
            + (["delete recordings row"] if rec else [])
            + ([f"set recording_status '{NOT_NEEDED}' (row kept)"] if keep_row else ["delete the call row"]))
    if not apply:
        print("\nWould: " + "; ".join(plan) + ".")
        if not keep_row:
            print("Note: with the row deleted, nothing stops the phone storing the call again if it "
                  "ever resends it (and then asking to upload its audio). --keep-row keeps the row "
                  f"as '{NOT_NEEDED}' so a resend is a no-op.")
        return

    why = f"--call {c.id} {names.get(c.user_id, '?')} {ist(c.started_at)}"
    for o in objs:
        delete_object(st, o["Key"], why)
    if rec:
        db.delete(rec)
        db.flush()
    if keep_row:
        c.recording_status = NOT_NEEDED
    else:
        db.delete(c)
    db.commit()
    dlog.info("DB: call %s recording row %s; call row %s", c.id, "deleted" if rec else "absent",
              f"kept as {NOT_NEEDED}" if keep_row else "deleted")
    print("\nDone: " + "; ".join(plan) + ".")


# ---------- --audit ----------

def mode_audit(db, st, apply: bool) -> None:
    names = agent_names(db)
    rows = (db.query(models.Call, models.Recording)
            .join(models.Recording, models.Recording.call_id == models.Call.id)
            .filter(models.Call.channel == CHANNEL_WHATSAPP, models.Recording.storage_key.isnot(None))
            .order_by(models.Call.started_at).all())
    present = {o["Key"]: o for o in all_objects(st)}
    print(f"WhatsApp calls with a recordings row: {len(rows)}; probing audio length...")
    keys = [r.storage_key for _, r in rows if r.storage_key in present]
    with ThreadPoolExecutor(PROBE_WORKERS) as pool:
        lengths = dict(zip(keys, pool.map(lambda k: probe_seconds(st, k), keys)))

    def line(c, r):
        a = lengths.get(r.storage_key)
        return (f"  {c.id}  {ist(c.started_at)}  {names.get(c.user_id, '?'):<14} "
                f"contact={c.contact_name!r:<28} call={mmss(c.duration_sec):<16} audio={mmss(a):<16} "
                f"src={c.source or '-':<12} dir={c.direction or '-':<8} "
                f"{'' if r.storage_key in present else '(file MISSING in bucket) '}{r.storage_key}")

    is_cube_only = lambda c: (c.source == "cube" and (c.direction or "").strip().lower() == "unknown")
    a_rows = [(c, r) for c, r in rows if is_cube_only(c) and r.storage_key in present]
    b_rows = [(c, r) for c, r in rows if lengths.get(r.storage_key) is not None
              and lengths[r.storage_key] > (c.duration_sec or 0) + AUDIO_OVER_CALL_SEC]
    c_rows = [(c, r) for c, r in rows if (lengths.get(r.storage_key) or 0) > LONG_AUDIO_SEC]
    unreadable = [(c, r) for c, r in rows if r.storage_key in present and lengths.get(r.storage_key) is None]

    # (d) audio on a missed/unanswered call: the row itself isn't answered, or
    # it's a Cube-only row whose notification matches (merge rules: same device,
    # same contact, Cube file 15 s before .. 2 min after) are all unanswered.
    devices = {c.device_id for c, _ in rows if is_cube_only(c)}
    notes = (db.query(models.Call).filter(models.Call.device_id.in_(devices),
                                          models.Call.channel == CHANNEL_WHATSAPP,
                                          models.Call.source == whatsapp_merge.SOURCE_NOTIFICATION).all()
             if devices else [])
    notes_by_device = {}
    for n in notes:
        notes_by_device.setdefault(n.device_id, []).append(n)
    d_rows = []
    for c, r in rows:
        if r.storage_key not in present:
            continue
        if not is_cube_only(c):
            if not whatsapp_merge.is_answered(c):
                d_rows.append((c, r, "the call itself is unanswered"))
            continue
        matches = [n for n in notes_by_device.get(c.device_id, [])
                   if n.started_at and c.started_at and whatsapp_merge._in_time(n, c)
                   and same_contact_name(n.contact_name, c.contact_name)]
        if matches and not any(whatsapp_merge.is_answered(n) for n in matches):
            d_rows.append((c, r, "matching notification(s) all unanswered: " + ", ".join(
                f"{ist(n.started_at)[11:19]} {n.direction} {n.duration_sec or 0}s" for n in matches)))

    print(f"\n(a) Cube-only WhatsApp rows (source 'cube', direction 'unknown') with audio stored: {len(a_rows)}")
    for c, r in a_rows:
        print(line(c, r))
    print(f"\n(b) WhatsApp audio more than {AUDIO_OVER_CALL_SEC}s longer than the call: {len(b_rows)}  [list only]")
    for c, r in b_rows:
        print(line(c, r))
    print(f"\n(c) WhatsApp audio over {LONG_AUDIO_SEC // 60} min: {len(c_rows)}  [list only]")
    for c, r in c_rows:
        print(line(c, r))
    print(f"\n(d) WhatsApp audio on a missed/unanswered call: {len(d_rows)}  [list only; 'also (a)' = "
          "deleted by (a) --apply]")
    for c, r, why in d_rows:
        print(line(c, r) + ("  [also (a)]" if is_cube_only(c) else ""))
        print(f"      -> {why}")
    if unreadable:
        print(f"\nAudio length unreadable (check by hand): {len(unreadable)}")
        for c, r in unreadable:
            print(line(c, r))

    if not apply:
        print(f"\nWould delete the audio of the {len(a_rows)} (a) call(s) and set them '{NOT_NEEDED}'. "
              "(b)/(c): nothing.")
        return
    for c, r in a_rows:
        assert c.channel == CHANNEL_WHATSAPP
        why = f"--audit (a) call {c.id} {names.get(c.user_id, '?')} {ist(c.started_at)}"
        for o in objects_for_call(st, c.id):
            delete_object(st, o["Key"], why)
        db.delete(r)
        c.recording_status = NOT_NEEDED
        db.flush()
        db.commit()  # per call, right after its objects are gone
        dlog.info("DB: call %s recording row deleted, recording_status=%s", c.id, NOT_NEEDED)
    print(f"\nDone: audio deleted for {len(a_rows)} (a) call(s).")


# ---------- --orphans ----------

def mode_orphans(db, st, apply: bool) -> None:
    referenced = {k for (k,) in db.query(models.Recording.storage_key)
                  .filter(models.Recording.storage_key.isnot(None)).all()}
    objs = all_objects(st)
    orphans = [o for o in objs if o["Key"] not in referenced]
    stems = {o["Key"].split(".", 1)[0] for o in orphans}
    calls = {c.id: c for c in db.query(models.Call).filter(models.Call.id.in_(stems)).all()} if stems else {}
    names = agent_names(db)
    cutoff = datetime.now(timezone.utc) - ORPHAN_MIN_AGE

    print(f"Bucket objects: {len(objs)}; referenced by a recordings row: {len(referenced)}; "
          f"orphans: {len(orphans)}")
    deletable, kept = [], []
    for o in sorted(orphans, key=lambda o: o["LastModified"]):
        c = calls.get(o["Key"].split(".", 1)[0])
        if c is None:
            label, ok = "no call row (dropped; only WhatsApp drops delete calls)", True
        elif c.channel != CHANNEL_WHATSAPP:
            label, ok = f"KEEP: phone call {c.id} ({names.get(c.user_id, '?')})", False
        else:
            label, ok = (f"WhatsApp call {c.id} exists ({names.get(c.user_id, '?')}, "
                         f"{ist(c.started_at)}, rec={c.recording_status}): leftover file"), True
        if ok and o["LastModified"] > cutoff:
            label, ok = f"KEEP: modified < {ORPHAN_MIN_AGE} ago (upload in flight?); " + label, False
        (deletable if ok else kept).append(o)
        print(f"  {'DEL ' if ok else 'KEEP'} {o['Key']:<45} {o['Size']:>12,} B  {ist(o['LastModified'])}  {label}")
    total = sum(o["Size"] for o in deletable)
    print(f"\nDeletable: {len(deletable)} ({total:,} B); kept: {len(kept)}")

    if not apply:
        print(f"Would delete the {len(deletable)} deletable orphan(s).")
        return
    for o in deletable:
        delete_object(st, o["Key"], f"--orphans {o['Size']} B modified {ist(o['LastModified'])}")
    print(f"Done: deleted {len(deletable)} orphan(s).")


# ---------- --trim ----------

def _ffmpeg(*args, timeout=900):
    import imageio_ffmpeg
    return subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-nostdin", *args],
                          capture_output=True, text=True, timeout=timeout)


def local_seconds(path: str):
    m = _DURATION_RE.search(_ffmpeg("-i", path, timeout=120).stderr)
    if not m:
        return None
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


def mode_trim(db, st, apply: bool, call_id) -> None:
    """Cut (b)/(c) recordings to duration_sec + TRIM_MARGIN_SEC, stored as M4A."""
    names = agent_names(db)
    q = (db.query(models.Call, models.Recording)
         .join(models.Recording, models.Recording.call_id == models.Call.id)
         .filter(models.Call.channel == CHANNEL_WHATSAPP, models.Recording.storage_key.isnot(None)))
    if call_id:
        q = q.filter(models.Call.id == call_id)
    rows = q.order_by(models.Call.started_at).all()
    if call_id and not rows:
        sys.exit(f"REFUSED: {call_id} is not a WhatsApp call with a stored recording. Nothing changed.")
    present = ({o["Key"]: o for o in objects_for_call(st, call_id)} if call_id
               else {o["Key"]: o for o in all_objects(st)})
    keys = [r.storage_key for _, r in rows if r.storage_key in present]
    print(f"WhatsApp recordings considered: {len(rows)}; probing audio length...")
    with ThreadPoolExecutor(PROBE_WORKERS) as pool:
        lengths = dict(zip(keys, pool.map(lambda k: probe_seconds(st, k), keys)))

    todo, skipped = [], []
    for c, r in rows:
        a = lengths.get(r.storage_key)
        keep = (c.duration_sec or 0) + TRIM_MARGIN_SEC
        if r.storage_key not in present:
            skipped.append((c, r, "file missing in bucket"))
        elif a is None:
            skipped.append((c, r, "audio length unreadable"))
        elif (c.duration_sec or 0) <= 0:
            skipped.append((c, r, "no talk time (0 s): check by hand"))
        elif not (a > (c.duration_sec or 0) + AUDIO_OVER_CALL_SEC or a > LONG_AUDIO_SEC):
            if call_id:
                skipped.append((c, r, f"not a (b)/(c) row (audio {mmss(a)}, call {mmss(c.duration_sec)})"))
        elif a <= keep:
            skipped.append((c, r, f"audio {mmss(a)} already within call + {TRIM_MARGIN_SEC}s"))
        else:
            todo.append((c, r, a, keep))

    print(f"\nTo trim (keep 0 s .. duration + {TRIM_MARGIN_SEC} s, store as M4A): {len(todo)}")
    for c, r, a, keep in todo:
        new_key = f"{c.id}{audio_convert.TARGET_EXTENSION}"
        print(f"  {c.id}  {ist(c.started_at)}  {names.get(c.user_id, '?'):<14} contact={c.contact_name!r}\n"
              f"      call {mmss(c.duration_sec)}  audio {mmss(a)} -> {mmss(keep)}   "
              f"{r.storage_key} ({present[r.storage_key]['Size']:,} B) -> {new_key}"
              f"{' (replaced in place)' if new_key == r.storage_key else ''}")
    if skipped:
        print(f"\nSkipped: {len(skipped)}")
        for c, r, why in skipped:
            print(f"  {c.id}  {names.get(c.user_id, '?')}: {why}")
    if not apply:
        print(f"\nWould trim {len(todo)} recording(s).")
        return

    for c, r, a, keep in todo:
        _trim_one(db, st, c, r, a, keep, present[r.storage_key]["Size"], names.get(c.user_id, "?"))
    print(f"\nDone: trimmed {len(todo)} recording(s).")


def _trim_one(db, st, c, r, old_len, keep, old_size, agent) -> None:
    import shutil
    import tempfile
    old_key = r.storage_key
    new_key = f"{c.id}{audio_convert.TARGET_EXTENSION}"
    work = tempfile.mkdtemp(prefix="trim-")
    try:
        src = os.path.join(work, "in" + os.path.splitext(old_key)[1])
        out = os.path.join(work, "out.m4a")
        try:
            st.client().download_file(st.bucket, old_key, src)
        except (ClientError, BotoCoreError) as e:
            raise StorageError(f"downloading {old_key}: {e}") from e
        res = _ffmpeg("-loglevel", "error", "-y", "-i", src, "-t", str(keep),
                      "-vn", "-c:a", "aac", "-b:a", "64k", "-ac", "1", "-movflags", "+faststart", out)
        if res.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) == 0:
            raise StorageError(f"ffmpeg failed trimming {old_key}: {res.stderr.strip()[-500:]}")
        new_len = local_seconds(out)
        if new_len is None or abs(new_len - keep) > 2:
            raise StorageError(f"trimmed {old_key} is {mmss(new_len)}, expected {mmss(keep)}; not uploaded")
        new_size = os.path.getsize(out)

        # Upload, then confirm the stored object is the new file before anything points at it.
        try:
            with open(out, "rb") as fh:
                st.put(new_key, fh, audio_convert.TARGET_CONTENT_TYPE)
            head = st.client().head_object(Bucket=st.bucket, Key=new_key)
        except (ClientError, BotoCoreError) as e:
            raise StorageError(f"uploading {new_key}: {e}") from e
        stored_len = probe_seconds(st, new_key)
        if head["ContentLength"] != new_size or stored_len is None or abs(stored_len - new_len) > 1:
            raise StorageError(f"uploaded {new_key} not confirmed (size {head['ContentLength']} vs {new_size}, "
                               f"length {mmss(stored_len)} vs {mmss(new_len)}); DB unchanged")
        dlog.info("UPLOADED trimmed %s (%s B, %.1f s) for call %s", new_key, new_size, new_len, c.id)

        r.storage_key = new_key
        r.size_bytes = new_size
        r.mime_type = audio_convert.TARGET_CONTENT_TYPE
        db.commit()
        if old_key != new_key:
            delete_object(st, old_key, f"--trim call {c.id}: replaced by {new_key}")
        dlog.info("TRIMMED call %s %s %s: %s %s B %.1f s -> %s %s B %.1f s (call %s s + %s s)",
                  c.id, agent, ist(c.started_at), old_key, old_size, old_len,
                  new_key, new_size, new_len, c.duration_sec, TRIM_MARGIN_SEC)
        print(f"  trimmed {c.id}: {old_key} {old_size:,} B {mmss(old_len)} -> "
              f"{new_key} {new_size:,} B {mmss(new_len)}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------- --strip ----------

def mode_strip(db, st, apply: bool, call_ids) -> None:
    """Delete the audio of these Cube-only WhatsApp calls; keep each row as not_needed.
    All ids are checked first: one bad id refuses the whole run."""
    names = agent_names(db)
    plan, problems = [], []
    for cid in call_ids:
        c = db.get(models.Call, cid)
        if c is None:
            problems.append(f"{cid}: no such call")
            continue
        if c.channel != CHANNEL_WHATSAPP or c.source != "cube" or \
                (c.direction or "").strip().lower() != "unknown":
            problems.append(f"{cid}: channel={c.channel!r} source={c.source!r} direction={c.direction!r} "
                            "(only Cube-only WhatsApp rows)")
            continue
        r = db.query(models.Recording).filter(models.Recording.call_id == c.id).first()
        objs = objects_for_call(st, c.id)
        if not r and not objs:
            problems.append(f"{cid}: no recording row and nothing stored")
            continue
        plan.append((c, r, objs))
    for c, r, objs in plan:
        files = ", ".join("%s (%s B)" % (o["Key"], format(o["Size"], ",")) for o in objs) or "no objects"
        print(f"  {c.id}  {ist(c.started_at)}  {names.get(c.user_id, '?'):<14} contact={c.contact_name!r} "
              f"call={mmss(c.duration_sec)} rec={c.recording_status}\n"
              f"      delete: {files}; recordings row {'delete' if r else 'none'}; "
              f"status -> {NOT_NEEDED}; row kept")
    if problems:
        print("\nREFUSED (nothing changed):\n  " + "\n  ".join(problems))
        return
    if not apply:
        print(f"\nWould strip the audio of {len(plan)} call(s).")
        return
    for c, r, objs in plan:
        why = f"--strip call {c.id} {names.get(c.user_id, '?')} {ist(c.started_at)}"
        for o in objs:
            delete_object(st, o["Key"], why)
        if r:
            db.delete(r)
        c.recording_status = NOT_NEEDED
        db.commit()
        dlog.info("DB: call %s recording row %s, recording_status=%s, row kept",
                  c.id, "deleted" if r else "absent", NOT_NEEDED)
    print(f"\nDone: stripped the audio of {len(plan)} call(s).")


# ---------- --url ----------

def mode_url(db, st, call_ids) -> None:
    names = agent_names(db)
    print(f"Signed URLs, valid {URL_EXPIRES_SEC // 60} min from now "
          f"({(datetime.now(IST) + timedelta(seconds=URL_EXPIRES_SEC)):%H:%M:%S IST}):\n")
    for cid in call_ids:
        row = (db.query(models.Call, models.Recording)
               .outerjoin(models.Recording, models.Recording.call_id == models.Call.id)
               .filter(models.Call.id == cid).first())
        if not row:
            print(f"  {cid}: no such call\n")
            continue
        c, r = row
        head = f"  {c.id}  {ist(c.started_at)}  {names.get(c.user_id, '?')}  contact={c.contact_name!r}  " \
               f"src={c.source} dir={c.direction} call={mmss(c.duration_sec)}"
        if c.channel != CHANNEL_WHATSAPP:
            print(head + "\n    not a WhatsApp call: skipped\n")
            continue
        if not r or not r.storage_key or not st.exists(r.storage_key):
            print(head + "\n    no stored recording\n")
            continue
        print(head + f"\n    {r.storage_key}  audio {mmss(probe_seconds(st, r.storage_key))}\n"
                     f"    {st.presigned_url(r.storage_key, URL_EXPIRES_SEC)}\n")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    m = p.add_mutually_exclusive_group(required=True)
    m.add_argument("--call", action="store_true",
                   help="one Cube-only WhatsApp call, found by --agent/--at/--duration[/--number]")
    m.add_argument("--audit", action="store_true", help="audit all WhatsApp recordings")
    m.add_argument("--orphans", action="store_true", help="bucket objects with no recordings row")
    m.add_argument("--trim", action="store_true",
                   help=f"cut (b)/(c) recordings to call duration + {TRIM_MARGIN_SEC} s")
    m.add_argument("--strip", action="append", metavar="CALL_ID",
                   help=f"delete this Cube-only WhatsApp call's audio, keep the row as '{NOT_NEEDED}' "
                        "(repeatable)")
    m.add_argument("--url", action="append", metavar="CALL_ID",
                   help=f"print a {URL_EXPIRES_SEC // 60}-min signed URL for this WhatsApp call's "
                        "recording (repeatable; read only)")
    p.add_argument("--agent", help="with --call: part of the agent's name (case-insensitive)")
    p.add_argument("--at", help='with --call: when the call started, "YYYY-MM-DD HH:MM" India time (±45 min)')
    p.add_argument("--duration", type=int, help="with --call: the call's duration_sec (±120)")
    p.add_argument("--number", help="with --call: digits of the number (spaces/+ ignored)")
    p.add_argument("--call-id", help="with --trim: only this call")
    p.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    p.add_argument("--yes", action="store_true", help="with --apply: don't ask to confirm the host")
    p.add_argument("--keep-row", action="store_true",
                   help=f"with --call: keep the call row (as '{NOT_NEEDED}') instead of deleting it")
    args = p.parse_args()
    if args.keep_row and not args.call:
        p.error("--keep-row only goes with --call")
    if args.call_id and not args.trim:
        p.error("--call-id only goes with --trim")
    target = None
    if args.call:
        if not (args.agent and args.at and args.duration is not None):
            p.error("--call needs --agent, --at and --duration")
        try:
            at = datetime.strptime(args.at, "%Y-%m-%d %H:%M").replace(tzinfo=IST)
        except ValueError:
            p.error('--at must be "YYYY-MM-DD HH:MM" (India time)')
        if args.number is not None and not digits(args.number):
            p.error("--number has no digits")
        target = argparse.Namespace(agent=args.agent, at=at, duration=args.duration, number=args.number)
    elif any(v is not None for v in (args.agent, args.at, args.duration, args.number)):
        p.error("--agent/--at/--duration/--number only go with --call")
    if args.url and args.apply:
        p.error("--url is read only")

    host = make_url(str(engine.url)).host or "?"
    st = open_storage()
    print(f"Database host: {host}")
    print(f"Storage: bucket {st.bucket!r} on {urlparse(os.environ['S3_ENDPOINT_URL']).hostname}")
    print("Mode: APPLY" if args.apply else "Mode: dry run (READ ONLY; nothing is changed; --apply to act)")
    if args.apply:
        if not args.yes:
            typed = input(f"Back up first. Type the host ({host}) to make the changes for real: ").strip()
            if typed != host:
                sys.exit("Host not confirmed; nothing changed.")
        log_path = setup_deletion_log()
        print(f"Deletion log: {log_path}")
        mode = next(n for n in ("call", "audit", "orphans", "trim", "strip") if getattr(args, n))
        dlog.info("RUN start: mode=%s%s host=%s bucket=%s", mode,
                  f" call_id={args.call_id}" if args.call_id else "", host, st.bucket)
    print()

    db = open_db(args.apply)
    try:
        if args.call:
            mode_call(db, st, args.apply, args.keep_row, target)
        elif args.audit:
            mode_audit(db, st, args.apply)
        elif args.trim:
            mode_trim(db, st, args.apply, args.call_id)
        elif args.strip:
            mode_strip(db, st, args.apply, args.strip)
        elif args.url:
            mode_url(db, st, args.url)
        else:
            mode_orphans(db, st, args.apply)
    except StorageError as e:
        db.rollback()
        dlog.error("RUN aborted: %s", e)
        sys.exit(f"\nFATAL storage error, stopped: {e}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
