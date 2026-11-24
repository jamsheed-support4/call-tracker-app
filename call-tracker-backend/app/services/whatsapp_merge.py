"""Merging a Cube-only WhatsApp call into the notification call of the same
real call.

Up to app v1.3.1 a contact name with "/" (WhatsApp "0016/2118 Lija James",
Cube's file "0016_2118 Lija James") never matched on the phone, so one answered
WhatsApp call became two rows: the notification call (no recording) and a
Cube-only fallback call (source 'cube', direction 'unknown') carrying the
recording. The app also never merges a notification that arrives more than 5
minutes after Cube's file. This module is the server's safety net for both,
used by /calls/batch (call_service.receive_batch) and by
scripts/merge_whatsapp_duplicates.py, with the same rules:

A Cube-only call and a notification call on the SAME device row are the same
call when their contact names match (core.contact_names.same_contact_name) and
the Cube file starts between CUBE_BEFORE_CALL (15 s) before and CUBE_AFTER_CALL
(2 min) after the notification call. Correct pairs start Cube 0-5 s after the
call; a Cube file from further before is an earlier, rejected attempt at the
same contact, never this call. Then:

- The notification call was answered (talk time, not missed/rejected/blocked)
  and has no recording yet: MERGE. The notification call keeps its type,
  direction and duration (and gets the Cube call's number if it had none); the
  Cube call's recording (or its too_large status) moves to it (is_group stays
  the notification call's: a Cube file can't tell a group call); the Cube row is
  deleted, and a CallKeyAlias maps the Cube call's client_key to the kept
  call, so the phone that made it can still resend it (skipped) and upload its
  recording under that key (attached to the kept call). Of several matching
  notification calls the closest in time wins; each takes one Cube call.
- Only unanswered notification calls match (0 s, or missed/rejected/blocked):
  the Cube file is Cube recording the ringing, whatever its length (as app
  v1.3.2 does: RECORDING_UNANSWERED). The Cube call is DROPPED: deleted with
  its recording, in the database and in storage, no alias. Each drop is logged
  (ids, contact name, Cube duration), to spot a listener that ever starts
  reporting real answered calls as unanswered. The app only sends finished
  calls, so a 0 s notification call never gains talk time later.
- It matches answered notification calls, but all of them already have a
  recording or took another Cube call: undecidable, so KEPT as its own call
  (logged). It may be a second file of that call or a call of its own; an
  unanswered call nearby doesn't make it ringing.
- Safety limit on the ringing drop: WhatsApp rings for about 45 s, so a Cube
  file longer than MAX_RINGING_SEC (90 s) on an unanswered call is not surely
  ringing: KEPT as undecided, WARNING "long Cube recording on unanswered call".
- An empty Cube file (0 s, or recording_status not_needed: no audio) is never
  merged: if it matches any notification call it is DROPPED like a short file
  (WARNING logged). Of several Cube files matching one answered call, the one
  with a stored recording, then the longest, is merged.
- It matches no notification call at all: a recording shorter than
  SHORT_CUBE_SEC is a stray (an attempt that never connected): DROPPED with
  its recording, WARNING logged. A longer one stays a Cube-only call.

Every deletion is a real DELETE, so list, stats, CSV export, health and
/integrations/calls never see the merged-away row.

Privacy: a Cube file can run on long after the call (room audio). A stored
Cube recording that moves to the kept call in a MERGE is trimmed to the kept
call (0 s .. duration_sec + 30 s, audio_trim) right after the commit
(trim_merged), unless its stored length is known to be within that already;
if trimming fails the audio is deleted and the kept call asks the phone for
it again (pending), so the untrimmed file never stays. A Cube-only call whose
audio was withheld (recording_status 'withheld', recording_service) carries
nothing: the kept call stays pending, and the phone's upload under the Cube
key is trimmed to the kept call.
"""
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app import models
from app.core.constants import (
    CHANNEL_WHATSAPP, is_cube_only_sql, is_no_recording_direction,
)
from app.core.contact_names import contact_name_key
from app.services import audio_trim

log = logging.getLogger(__name__)

# How far the Cube file's start may be from the notification call's start:
# at most this much before it...
CUBE_BEFORE_CALL = timedelta(seconds=15)
# ...and at most this much after it.
CUBE_AFTER_CALL = timedelta(minutes=2)
# A Cube file matching no call, shorter than this, is dropped.
SHORT_CUBE_SEC = 5
# A Cube file on an unanswered call is dropped as ringing only up to this long
# (WhatsApp rings for ~45 s); a longer one is kept as undecided.
MAX_RINGING_SEC = 90
SOURCE_NOTIFICATION = "notification"

MERGE = "merge"   # Cube call merged into the notification call
DROP = "drop"     # Cube call deleted: ringing of an unanswered call, or a short unmatched file
KEEP = "keep"     # Cube call left alone: undecidable (see the reasons)

# Why a pair got its action.
REASON_MERGE = "merge"                  # MERGE
REASON_RINGING = "ringing"              # DROP: matches only unanswered calls, <= MAX_RINGING_SEC
REASON_EMPTY = "empty"                  # DROP: 0 s / no audio, matches a notification call
REASON_SHORT_UNMATCHED = "short"        # DROP: matches nothing, < SHORT_CUBE_SEC
REASON_HAS_RECORDING = "has_recording"  # KEEP: its answered match already has a recording
REASON_LONG_RINGING = "long_ringing"    # KEEP: > MAX_RINGING_SEC on an unanswered call

# For the cleanup script's output.
REASON_TEXT = {
    REASON_MERGE: "",
    REASON_RINGING: "ringing of an unanswered call",
    REASON_EMPTY: "empty Cube file (0 s / no recording), never merged",
    REASON_SHORT_UNMATCHED: "short Cube file matching no call",
    REASON_HAS_RECORDING: "undecided: answered call already has a recording",
    REASON_LONG_RINGING: f"undecided: long Cube recording on unanswered call (> {MAX_RINGING_SEC} s)",
}

# recording_status values carried from the Cube call to the kept call.
_CARRIED_STATUSES = ("uploaded", "too_large")


@dataclass
class Pair:
    action: str                  # MERGE / DROP / KEEP
    cube: models.Call
    notification: Optional[models.Call]  # None: a short Cube file matching no call (DROP)
    reason: str = REASON_MERGE
    # MERGE: the moved recording must be trimmed to the kept call after the commit (trim_merged).
    trim: bool = False

    def describe(self) -> str:
        """One line for logs and the cleanup script."""
        notification = _brief(self.notification) if self.notification is not None else "none"
        return f"{self.action} ({self.reason}): notification {notification}  <->  cube {_brief(self.cube)}"


def _brief(c: models.Call) -> str:
    started = c.started_at.isoformat(timespec="seconds") if c.started_at else "?"
    return (f"{c.id} [{started}, {c.direction}, {c.duration_sec or 0}s, rec={c.recording_status}] "
            f"{c.contact_name!r}")


def is_answered(call: models.Call) -> bool:
    """Talk time, and not a missed/rejected/blocked call."""
    return (call.duration_sec or 0) > 0 and not is_no_recording_direction(call.direction)


def is_empty(cube: models.Call) -> bool:
    """A Cube call with no audio to give: 0 s, or stored as not_needed."""
    return (cube.duration_sec or 0) <= 0 or cube.recording_status == "not_needed"


def _gap(a: models.Call, b: models.Call) -> timedelta:
    return abs(a.started_at - b.started_at)


def _in_time(notification: models.Call, cube: models.Call) -> bool:
    """The Cube file starts at most CUBE_BEFORE_CALL before, and at most
    CUBE_AFTER_CALL after, the notification call."""
    offset = cube.started_at - notification.started_at
    return -CUBE_BEFORE_CALL <= offset <= CUBE_AFTER_CALL


def _windows(times: Iterable[datetime], before: timedelta, after: timedelta) -> list[tuple[datetime, datetime]]:
    """[t - before, t + after] around each time, overlaps joined."""
    out: list[list[datetime]] = []
    for t in sorted(times):
        lo, hi = t - before, t + after
        if out and lo <= out[-1][1]:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return [(lo, hi) for lo, hi in out]


def _in_windows(column, windows):
    return or_(*(column.between(lo, hi) for lo, hi in windows))


def _cube_calls_q(db: Session, device_id: str):
    c = models.Call
    return db.query(c).filter(
        c.device_id == device_id,
        is_cube_only_sql(c.channel, c.source, c.direction),
        c.started_at.isnot(None),
    )


def find_pairs(db: Session, device_id: str, cube_calls: list[models.Call], *, lock: bool = False) -> list[Pair]:
    """What to do with each of these Cube-only calls (all on device_id): the
    ones matching a notification call on the same device, and short ones
    matching nothing (see the module doc). Longer Cube calls matching nothing
    are left out. lock=True takes row locks on the notification calls (and the
    caller should have locked the Cube calls)."""
    cube_calls = sorted((c for c in cube_calls if c.started_at is not None),
                        key=lambda c: (c.started_at, c.id))
    if not cube_calls:
        return []
    c = models.Call
    # Notification calls starting CUBE_AFTER_CALL before to CUBE_BEFORE_CALL after a Cube file.
    q = db.query(c).filter(
        c.device_id == device_id,
        c.channel == CHANNEL_WHATSAPP,
        c.source == SOURCE_NOTIFICATION,
        _in_windows(c.started_at, _windows((x.started_at for x in cube_calls),
                                           before=CUBE_AFTER_CALL, after=CUBE_BEFORE_CALL)),
    )
    if lock:
        q = q.with_for_update().populate_existing()
    notifications = q.all()
    ids = [n.id for n in notifications]
    # A notification call that has a recording, or already took a Cube call, takes no other.
    taken = {n.id for n in notifications if n.recording_status == "uploaded"}
    if ids:
        taken |= {cid for (cid,) in db.query(models.Recording.call_id).filter(models.Recording.call_id.in_(ids))}
        taken |= {cid for (cid,) in db.query(models.CallKeyAlias.call_id)
                  .filter(models.CallKeyAlias.call_id.in_(ids))}
    by_name: dict[str, list[models.Call]] = {}
    for n in notifications:
        key = contact_name_key(n.contact_name)
        if key:
            by_name.setdefault(key, []).append(n)

    # Cube files with a stored recording go first, then the longest: of several
    # matching one answered call, that one is merged.
    with_audio = {x.id for x in cube_calls if x.recording_status in _CARRIED_STATUSES}
    with_audio |= {cid for (cid,) in db.query(models.Recording.call_id)
                   .filter(models.Recording.call_id.in_([x.id for x in cube_calls]))}
    ordered = sorted(cube_calls, key=lambda x: (x.id not in with_audio, -(x.duration_sec or 0),
                                                x.started_at, x.id))

    def closest(calls, cube):
        return min(calls, key=lambda n: (_gap(n, cube), n.id))

    pairs = []
    for cube in ordered:
        candidates = [n for n in by_name.get(contact_name_key(cube.contact_name), [])
                      if n.started_at is not None and _in_time(n, cube)]
        if not candidates:
            if (cube.duration_sec or 0) < SHORT_CUBE_SEC:
                pairs.append(Pair(DROP, cube, None, REASON_SHORT_UNMATCHED))
            continue
        answered = [n for n in candidates if is_answered(n)]
        if is_empty(cube):  # never merged: it has nothing to give the call
            pairs.append(Pair(DROP, cube, closest(answered or candidates, cube), REASON_EMPTY))
            continue
        free = [n for n in answered if n.id not in taken]
        if free:
            best = closest(free, cube)
            taken.add(best.id)
            pairs.append(Pair(MERGE, cube, best, REASON_MERGE))
        elif answered:
            pairs.append(Pair(KEEP, cube, closest(answered, cube), REASON_HAS_RECORDING))
        elif (cube.duration_sec or 0) > MAX_RINGING_SEC:  # too long to be sure it is ringing
            pairs.append(Pair(KEEP, cube, closest(candidates, cube), REASON_LONG_RINGING))
        else:  # only unanswered calls: ringing
            pairs.append(Pair(DROP, cube, closest(candidates, cube), REASON_RINGING))
    pairs.sort(key=lambda p: (p.cube.started_at, p.cube.id))
    return pairs


def apply_pairs(db: Session, pairs: list[Pair]) -> list[str]:
    """Carry out MERGE and DROP pairs (KEEP only logs) in the
    caller's transaction (flushed, not committed). Returns the storage keys of
    dropped recordings: delete them from storage after the commit
    (delete_stored)."""
    stale_keys = []
    for p in pairs:
        if p.action == MERGE:
            p.trim = _merge(db, p.cube, p.notification)
            log.info("WhatsApp merge: %s%s", p.describe(), " (recording to be trimmed)" if p.trim else "")
        elif p.reason == REASON_SHORT_UNMATCHED:
            stale_keys += _drop(db, p.cube)
            log.warning(
                "WhatsApp short Cube call dropped: cube call %s (%ss, %r) matched no call on device %s",
                p.cube.id, p.cube.duration_sec or 0, p.cube.contact_name, p.cube.device_id)
        elif p.reason == REASON_EMPTY:
            stale_keys += _drop(db, p.cube)
            log.warning(
                "WhatsApp empty Cube call dropped (never merged): cube call %s (%ss, rec=%s, %r) "
                "matched notification call %s (%s, %ss, %r) on device %s",
                p.cube.id, p.cube.duration_sec or 0, p.cube.recording_status, p.cube.contact_name,
                p.notification.id, p.notification.direction, p.notification.duration_sec or 0,
                p.notification.contact_name, p.cube.device_id)
        elif p.action == DROP:
            stale_keys += _drop(db, p.cube)
            # Grep for this: many long ones would mean the listener reports
            # answered calls as unanswered.
            log.warning(
                "WhatsApp ringing dropped: cube call %s (%ss, %r) matched unanswered notification "
                "call %s (%s, %ss, %r) on device %s",
                p.cube.id, p.cube.duration_sec or 0, p.cube.contact_name,
                p.notification.id, p.notification.direction, p.notification.duration_sec or 0,
                p.notification.contact_name, p.cube.device_id)
        elif p.reason == REASON_LONG_RINGING:
            log.warning(
                "WhatsApp long Cube recording on unanswered call, kept (undecided): cube call %s "
                "(%ss, %r) matched unanswered notification call %s (%s, %ss, %r) on device %s",
                p.cube.id, p.cube.duration_sec or 0, p.cube.contact_name,
                p.notification.id, p.notification.direction, p.notification.duration_sec or 0,
                p.notification.contact_name, p.cube.device_id)
        else:
            log.info("WhatsApp merge: Cube call kept, its answered notification call already has "
                     "a recording: %s", p.describe())
    db.flush()
    return stale_keys


def _merge(db: Session, cube: models.Call, kept: models.Call) -> bool:
    """Returns whether the moved recording must be trimmed to the kept call."""
    rec = db.query(models.Recording).filter(models.Recording.call_id == cube.id).first()
    trim = False
    if rec is not None:
        rec.call_id = kept.id
        kept.recording_status = "uploaded"
        trim = not _within_call(rec, kept)
    elif cube.recording_status in _CARRIED_STATUSES:
        kept.recording_status = cube.recording_status
    if not kept.phone_number and cube.phone_number:
        kept.phone_number = cube.phone_number
        kept.phone_normalized = cube.phone_normalized
    # Any alias that pointed at the Cube call (none expected) follows it.
    db.query(models.CallKeyAlias).filter(models.CallKeyAlias.call_id == cube.id).update(
        {models.CallKeyAlias.call_id: kept.id}, synchronize_session=False)
    db.add(models.CallKeyAlias(
        device_id=cube.device_id,
        client_key=cube.client_key,
        call_id=kept.id,
        merged_started_at=cube.started_at,
        merged_duration_sec=cube.duration_sec,
        merged_contact_name=cube.contact_name,
    ))
    db.flush()  # the recording points at the kept call before the Cube row goes
    db.delete(cube)
    return trim


def _within_call(rec: models.Recording, call: models.Call) -> bool:
    """The stored recording is known to be no longer than what is kept of the call."""
    return (rec.stored_duration_sec is not None and rec.stored_duration_sec
            <= audio_trim.keep_seconds(call.duration_sec) + audio_trim.LENGTH_TOLERANCE_SEC)


def trim_merged(db: Session, pairs: list[Pair]) -> None:
    """After the commit of apply_pairs: trim each merged recording that needs
    it (Pair.trim) to its kept call. Never raises (see trim_stored_recording)."""
    for p in pairs:
        if p.action == MERGE and p.trim:
            trim_stored_recording(db, p.notification.id)


def trim_stored_recording(db: Session, call_id: str) -> None:
    """Trim a WhatsApp call's stored recording to 0 s .. duration_sec + 30 s,
    stored as <call id>.m4a; the old object is deleted once the row points at
    the new one. A recording already within that is only measured. Commits.

    If anything fails, the recording is not left untrimmed: its row is
    deleted, the call goes back to 'pending' (the phone is asked for it again,
    and that upload is trimmed) and the stored object is deleted (a failed
    delete leaves an orphan no row points at). Logged, never raised."""
    import shutil
    import tempfile

    from app import storage
    from app.services import audio_convert

    call = db.get(models.Call, call_id)
    rec = db.query(models.Recording).filter(models.Recording.call_id == call_id).first()
    if call is None or rec is None or not rec.storage_key:
        return
    store = storage.get_storage()
    keep = audio_trim.keep_seconds(call.duration_sec)
    old_key, new_key = rec.storage_key, None
    work = tempfile.mkdtemp(prefix="rec-merge-trim-")
    try:
        src = os.path.join(work, "in" + audio_convert.extension_of(old_key))
        try:
            stored = store.open(old_key)
        except storage.FileNotFound:
            # Nothing stored, so nothing to trim; the row stays (playback says "File missing").
            log.warning("WhatsApp merged recording for call %s not trimmed: %s is not in storage",
                        call_id, old_key)
            return
        try:
            with open(src, "wb") as fh:
                shutil.copyfileobj(stored.body, fh, audio_trim.COPY_CHUNK_BYTES)
        finally:
            stored.body.close()
        source_sec = audio_trim.probe_seconds(src)
        original_sec = rec.source_duration_sec if rec.source_duration_sec is not None else source_sec
        if source_sec is not None and source_sec <= keep + audio_trim.LENGTH_TOLERANCE_SEC:
            rec.source_duration_sec = _whole(original_sec)
            rec.stored_duration_sec = _whole(source_sec)
            db.commit()
            log.info("WhatsApp merged recording within the call: call %s, stored %.1f s (kept 0 s .. %s s)",
                     call_id, source_sec, keep)
            return
        out = os.path.join(work, "out" + audio_convert.TARGET_EXTENSION)
        stored_sec = audio_trim.trim_file(src, keep, out, source_sec)
        new_key = f"{call.id}{audio_convert.TARGET_EXTENSION}"
        with open(out, "rb") as fh:
            store.put(new_key, fh, audio_convert.TARGET_CONTENT_TYPE)
        rec.storage_key = new_key
        rec.size_bytes = os.path.getsize(out)
        rec.mime_type = audio_convert.TARGET_CONTENT_TYPE
        rec.source_duration_sec = _whole(original_sec)
        rec.stored_duration_sec = _whole(stored_sec)
        db.commit()
        trimmed = (original_sec - stored_sec) if original_sec is not None else None
        log.info("WhatsApp merged recording trimmed: call %s, file %s, stored %.1f s, trimmed %s "
                 "(kept 0 s .. call %s s + %s s)", call_id, _sec(original_sec), stored_sec, _sec(trimmed),
                 call.duration_sec or 0, audio_trim.KEEP_AFTER_CALL_SEC)
        if old_key != new_key:
            delete_stored([old_key])
    except Exception:
        log.exception("WhatsApp merged recording for call %s could not be trimmed: deleting it "
                      "(the phone is asked for it again)", call_id)
        db.rollback()
        rec = db.query(models.Recording).filter(models.Recording.call_id == call_id).first()
        call = db.get(models.Call, call_id)
        keys = {k for k in (old_key, new_key, rec.storage_key if rec is not None else None) if k}
        if rec is not None:
            db.delete(rec)
        if call is not None:
            call.recording_status = "pending"
        db.commit()
        delete_stored(sorted(keys))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _whole(sec: Optional[float]) -> Optional[int]:
    return None if sec is None else int(round(sec))


def _sec(sec: Optional[float]) -> str:
    return "?" if sec is None else f"{sec:.1f} s"


def _drop(db: Session, cube: models.Call) -> list[str]:
    keys = []
    rec = db.query(models.Recording).filter(models.Recording.call_id == cube.id).first()
    if rec is not None:
        if rec.storage_key:
            keys.append(rec.storage_key)
        db.delete(rec)
        db.flush()
    db.delete(cube)
    return keys


class NotACubeCall(ValueError):
    """A call given to drop by hand isn't a WhatsApp Cube call (or doesn't exist)."""


def check_droppable(call: Optional[models.Call], call_id: str) -> models.Call:
    """The call, if it can be dropped by hand: it exists and is channel
    'whatsapp', source 'cube'. Raises NotACubeCall otherwise."""
    if call is None:
        raise NotACubeCall(f"call {call_id} not found")
    if call.channel != CHANNEL_WHATSAPP or call.source != "cube":
        raise NotACubeCall(f"call {call_id} is channel={call.channel!r}, source={call.source!r}: "
                           "only WhatsApp Cube calls (channel 'whatsapp', source 'cube') can be dropped")
    return call


def drop_cube_call(db: Session, call: models.Call) -> list[str]:
    """Drop one WhatsApp Cube call by hand (scripts/merge_whatsapp_duplicates.py
    --drop-cube-call) the same way as a ringing drop: the row and its recording
    row are deleted and a WARNING logged, in the caller's transaction (flushed,
    not committed). Returns the storage keys to delete after the commit
    (delete_stored). Raises NotACubeCall for anything but a WhatsApp Cube call."""
    check_droppable(call, call.id)
    log.warning("WhatsApp Cube call dropped by hand: cube call %s [%s, %s, %ss, rec=%s] %r on device %s",
                call.id, call.started_at.isoformat(timespec="seconds") if call.started_at else "?",
                call.direction, call.duration_sec or 0, call.recording_status,
                call.contact_name, call.device_id)
    keys = _drop(db, call)
    db.flush()
    return keys


def delete_stored(keys: list[str]) -> None:
    """Remove dropped recordings from storage, after the commit. A failure only
    leaves an orphan file: logged, never raised."""
    if not keys:
        return
    from app import storage
    store = storage.get_storage()
    for key in keys:
        try:
            store.delete(key)
        except Exception:
            log.exception("Could not delete dropped recording %s from storage", key)


def reconcile_batch(db: Session, device_id: str, rows: list[dict]) -> tuple[list[Pair], list[str]]:
    """After /calls/batch stored rows (dicts as call_service builds them) on
    device_id: find and apply the pairs involving them, i.e. their Cube-only
    calls, and Cube-only calls near their notification calls. Returns the
    applied pairs and the storage keys to delete after the commit."""
    wa = [r for r in rows if r.get("channel") == CHANNEL_WHATSAPP and r.get("started_at") is not None]
    cube_keys = {r["client_key"] for r in wa if r.get("source") == "cube"}
    notif_times = [r["started_at"] for r in wa if r.get("source") == SOURCE_NOTIFICATION]
    conditions = []
    if cube_keys:
        conditions.append(models.Call.client_key.in_(cube_keys))
    if notif_times:
        # Cube files starting CUBE_BEFORE_CALL before to CUBE_AFTER_CALL after a sent call.
        conditions.append(_in_windows(models.Call.started_at, _windows(
            (_aware(t) for t in notif_times), before=CUBE_BEFORE_CALL, after=CUBE_AFTER_CALL)))
    if not conditions:
        return [], []
    cubes = _cube_calls_q(db, device_id).filter(or_(*conditions)).with_for_update().populate_existing().all()
    pairs = find_pairs(db, device_id, cubes, lock=True)
    return pairs, apply_pairs(db, pairs)


def reconcile_device(db: Session, device_id: str, *, apply: bool) -> tuple[list[Pair], list[str]]:
    """Every pair on one device row (the cleanup script). With apply=False
    nothing is changed and no storage keys are returned."""
    cubes = _cube_calls_q(db, device_id)
    if apply:
        cubes = cubes.with_for_update().populate_existing()
    pairs = find_pairs(db, device_id, cubes.all(), lock=apply)
    return pairs, (apply_pairs(db, pairs) if apply else [])


def _aware(t: datetime) -> datetime:
    # A naive time from the batch is read as UTC, as everywhere in call_service.
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def alias_targets(db: Session, user_id: str, device_id: str, keys: set[str]) -> dict[str, tuple[str, str]]:
    """client_key -> (alias device_id, call_id) for these keys aliased on any
    of the user's device rows; device_id's own alias wins over another row's."""
    if not keys:
        return {}
    a = models.CallKeyAlias
    rows = (
        db.query(a.client_key, a.device_id, a.call_id)
        .join(models.Device, models.Device.id == a.device_id)
        .filter(models.Device.user_id == user_id, a.client_key.in_(keys))
    )
    out: dict[str, tuple[str, str]] = {}
    for key, alias_device, call_id in rows:
        if key not in out or alias_device == device_id:
            out[key] = (alias_device, call_id)
    return out


def resolve_alias(db: Session, device_id: str, client_key: str) -> Optional[models.Call]:
    """The call a merged-away Cube call's key on this device now means, or None."""
    return (
        db.query(models.Call)
        .join(models.CallKeyAlias, models.CallKeyAlias.call_id == models.Call.id)
        .filter(models.CallKeyAlias.device_id == device_id, models.CallKeyAlias.client_key == client_key)
        .first()
    )
