"""Calls: storing what the phone syncs (/calls/batch), and finding, sorting and
exporting calls for the dashboard (/admin/calls, /admin/calls/export).

Takes a DB session and plain values, never FastAPI types. Failures are raised
as app.services.errors exceptions; the routes map them to HTTP.

CallFilters / filter_calls is the one definition of "the calls matching these
filters": the list, its total, the CSV export (and any report or worker that
needs the same calls) all go through it, so they always agree.
"""
import csv
import io
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Iterator, Mapping, Optional, Union

from sqlalchemy import DateTime, Integer, String, case, column, func, or_, update, values
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Query, Session, joinedload

from app import models
from app.core.constants import (
    CHANNEL_PHONE, CHANNEL_WHATSAPP, CHANNELS, IST, OUTCOMES, RECORDING_NOT_WANTED_STATUSES, RECORDING_WITHHELD_STATUS, as_ist, is_no_recording_direction, is_no_recording_direction_sql,
    UNANSWERED_OUTCOME, call_outcome, is_unanswered_sql, normalize_direction,
    wants_recording, wants_recording_sql,
)
from app.core.phone import normalize_phone
from app.services.device_service import DEVICE_NOT_ACTIVE
from app.services import whatsapp_merge
from app.services.missed_callbacks import phone_key
from app.services.errors import Forbidden, NotFound, Unauthorized, ValidationFailed
from app.services.validation import canonical_uuid

DEVICE_NOT_FOUND = "Device not found"
DEVICE_NOT_YOURS = "This device belongs to another user"

# /admin/calls page size: the default, and the most one page may hold.
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 500

# Columns the dashboard table may sort by; anything else falls back to the default.
SORTABLE_CALL_COLUMNS = {
    "started_at": models.Call.started_at,
    "duration_sec": models.Call.duration_sec,
}

# Channel, Contact name and Outcome were added last, so earlier columns keep their positions.
EXPORT_HEADER = ["Date & time (IST)", "Agent", "Phone/Contact", "Direction", "Duration", "Recording",
                 "Channel", "Contact name", "Outcome"]
EXPORT_CHUNK = 500  # rows fetched from the DB (and written out) at a time


# ---------- sync from the phone ----------

# Most calls one /calls/batch may carry. The Android app sends one page of
# CallLogReader.DEFAULT_LIMIT (200) per request, so this is 10x headroom; it
# also keeps the INSERT well under Postgres's bind-parameter limit.
MAX_BATCH_CALLS = 2000
BATCH_TOO_LARGE = (
    f"Too many calls in one batch: send at most {MAX_BATCH_CALLS} per request"
)


# Two calls of one agent with the same number (last 10 digits) and type that
# start this close together are the same real call (see _same_call_stored).
DUPLICATE_WINDOW = timedelta(seconds=2)


@dataclass
class BatchResult:
    received: int               # calls sent in the batch (not how many were new)
    need_recording: list[str]   # phone calls: client_call_ids whose recording we still want
    # Sent calls not stored because the agent already has them under another
    # device row or client_call_id (resend guard, WhatsApp client_key guard,
    # same-call guard). A plain resend of this device's own call (same
    # client_call_id) is not counted.
    duplicates_skipped: int = 0
    # WhatsApp calls whose recording we still want, by client_key (the id the
    # app knows them by). Old app versions never send WhatsApp calls.
    need_recording_keys: list[str] = field(default_factory=list)


def _safe_normalize_phone(raw: Any) -> Optional[str]:
    """normalize_phone, but never raising: a number we can't read must not
    fail the sync, it is just stored without a normalised form (NULL)."""
    try:
        return normalize_phone(raw)
    except Exception:
        logging.exception("Could not normalise phone number %r", raw)
        return None


def _call_row(device_id: str, user_id: str, call: Mapping[str, Any]) -> dict:
    duration = call.get("duration_sec", 0)
    # Missed/rejected/blocked: any reported duration is ring time, not a call.
    if is_no_recording_direction(call["direction"]):
        duration = 0
    return {
        "device_id": device_id,
        "user_id": user_id,
        "client_call_id": call["client_call_id"],
        "phone_number": call.get("phone_number"),
        "phone_normalized": _safe_normalize_phone(call.get("phone_number")),
        "contact_name": call.get("contact_name"),
        "direction": call["direction"],
        "started_at": call["started_at"],
        "duration_sec": duration,
        "channel": call.get("channel") or CHANNEL_PHONE,
        "client_key": call.get("client_key"),
        "source": call.get("source"),
        "is_group": call.get("is_group"),
        # Only calls with talk time that can have audio are asked for:
        # incoming/outgoing, and Cube-only WhatsApp calls (wants_recording).
        "recording_status": "pending" if duration > 0 and wants_recording(
            call["direction"], call.get("channel") or CHANNEL_PHONE, call.get("source"),
        ) else "not_needed",
    }


def receive_batch(
    db: Session,
    user_id: str,
    device_id: str,
    calls: Iterable[Mapping[str, Any]],
) -> BatchResult:
    """Store calls synced from user_id's active device. Commits once.

    Each call is a mapping with client_call_id, direction, started_at and
    optionally phone_number, contact_name, duration_sec, channel (default
    'phone'), and for WhatsApp calls client_key, source and is_group (schemas.calls.CallIn
    has already checked them and set a WhatsApp call's client_call_id to
    'wa:' + client_key). Calls are filed under user_id (the authenticated
    user), never under anything the phone claims.

    Safe to resend: a call this device already sent (same client_call_id) is
    not stored again and keeps its first version (uq_device_call + ON CONFLICT
    DO NOTHING), with one exception: a stored call that had no talk time
    ("not_needed", duration 0) and is resent with talk time gets that duration,
    and becomes "pending" (its recording is wanted) if it is incoming/outgoing.

    Also skipped: a call already stored on another of the user's devices with
    the same client_call_id AND started_at. That is this phone resending a call
    it sent before it was re-paired (re-pairing creates a new device row); a
    different phone's call with the same client_call_id has another start time
    and is stored.

    And skipped: a call matching one the user already has stored (on any
    device row, under another client_call_id) or sent earlier in this batch,
    with the same phone number (last 10 digits), the same type, and a start
    time within DUPLICATE_WINDOW. That is the same real call read again by a
    reinstalled app, whose call log ids start over. A call this device already
    stored under the same client_call_id is never skipped this way: it is the
    plain resend handled by uq_device_call above. Only phone calls are checked,
    and only against phone calls: WhatsApp calls are deduped by client_key.

    And skipped: a WhatsApp call whose client_key the user already has on a
    WhatsApp call on another of their device rows, whatever its start time.
    That is a reinstalled or re-paired phone resending a WhatsApp call it
    synced before (the key is the app's own id for the call). The same key on
    this device is the plain resend above, and other users are never checked.

    And WhatsApp Cube-only calls are merged into the notification call of the
    same real call on this device, whichever of the two arrives first, or
    dropped as Cube recording the ringing of an unanswered call
    (services/whatsapp_merge.py). A merged Cube call's key is an alias of the
    kept call: a resend of it is skipped, and while the kept call wants its
    recording the key is in need_recording_keys, so an old app uploads the
    Cube file under it (recording_service resolves the alias). Merged and
    dropped Cube calls sent in this batch count in duplicates_skipped.

    Raises Unauthorized(DEVICE_NOT_ACTIVE) for a device row that a newer
    pairing has replaced (only tokens without device claims get this far).

    need_recording is read from the stored rows after that, in batch order:
    every sent phone call (incoming/outgoing) whose recording is still wanted
    (any status not in RECORDING_NOT_WANTED_STATUSES, e.g. pending /
    not_found), by client_call_id. need_recording_keys is the same for WhatsApp
    calls (incoming/outgoing, and Cube-only calls with talk time), by client_key. Calls skipped by the resend or same-call guard are
    in neither, nor are WhatsApp calls skipped by the client_key guard.
    """
    calls = list(calls)
    if len(calls) > MAX_BATCH_CALLS:
        raise ValidationFailed(BATCH_TOO_LARGE)

    # Calls may only be filed under the caller's own, still active, device.
    device_id = canonical_uuid(device_id, "device_id")
    user_id = canonical_uuid(user_id, "user_id")
    device = (
        db.query(models.Device.user_id, models.Device.deactivated_at)
        .filter(models.Device.id == device_id)
        .first()
    )
    if device is None:
        raise NotFound(DEVICE_NOT_FOUND)
    if device.user_id != user_id:
        raise Forbidden(DEVICE_NOT_YOURS)
    if device.deactivated_at is not None:
        raise Unauthorized(DEVICE_NOT_ACTIVE)

    rows = [_call_row(device_id, user_id, c) for c in calls]
    if not rows:
        return BatchResult(received=0, need_recording=[])

    # WhatsApp keys of Cube calls merged into another call (whatsapp_merge):
    # never stored again; asked for below when the kept call wants a recording.
    aliases = whatsapp_merge.alias_targets(db, user_id, device_id, {
        r["client_key"] for r in rows if r["channel"] == CHANNEL_WHATSAPP and r["client_key"]})
    aliased = {i for i, r in enumerate(rows) if r["channel"] == CHANNEL_WHATSAPP and r["client_key"] in aliases}
    skipped = set(aliased)
    skipped |= _stored_on_other_devices(db, user_id, device_id, rows)
    skipped |= _whatsapp_key_on_other_devices(db, user_id, device_id, rows)
    skipped |= _same_call_stored(db, user_id, device_id, rows, skipped)
    new_rows = [r for i, r in enumerate(rows) if i not in skipped]
    merged_keys: set[str] = set()
    stale_recordings: list[str] = []
    pairs: list[whatsapp_merge.Pair] = []
    if new_rows:
        stmt = pg_insert(models.Call).values(new_rows).on_conflict_do_nothing(constraint="uq_device_call")
        db.execute(stmt)
        _gain_talk_time(db, device_id, new_rows)
        # Cube-only calls that are the same call as a notification call
        # (either may be the one just sent): merged, or dropped as ringing
        # of an unanswered call (any length).
        pairs, stale_recordings = whatsapp_merge.reconcile_batch(db, device_id, new_rows)
        merged_keys = {p.cube.client_key for p in pairs if p.action != whatsapp_merge.KEEP}
    db.commit()
    whatsapp_merge.delete_stored(stale_recordings)
    # A stored Cube recording that moved to a kept call: cut to that call (privacy).
    whatsapp_merge.trim_merged(db, pairs)

    # A sent Cube call merged away now (or before) counts as skipped.
    for i, r in enumerate(rows):
        if i not in skipped and r["channel"] == CHANNEL_WHATSAPP and r["client_key"] in merged_keys:
            skipped.add(i)
    aliases = whatsapp_merge.alias_targets(db, user_id, device_id, {
        r["client_key"] for r in rows if r["channel"] == CHANNEL_WHATSAPP and r["client_key"]})
    # Their keys are asked for while the kept call (on this device) still wants
    # its recording: old app versions upload the Cube file under the Cube key.
    alias_wanted = _aliases_wanting_recording(db, device_id, aliases)

    # Skipped calls are never asked for: the call is stored under another row.
    client_ids = [r["client_call_id"] for i, r in enumerate(rows) if i not in skipped]
    wanted = {
        cid: (channel, key) for cid, channel, key in db.query(
            models.Call.client_call_id, models.Call.channel, models.Call.client_key,
        ).filter(
            models.Call.device_id == device_id,
            models.Call.client_call_id.in_(client_ids),
            models.Call.recording_status.notin_(RECORDING_NOT_WANTED_STATUSES),
            wants_recording_sql(models.Call),
        )
    }
    need_recording, need_keys = [], []
    for i, r in enumerate(rows):  # batch order, as before
        cid = r["client_call_id"]
        if r["channel"] == CHANNEL_WHATSAPP and r["client_key"] in alias_wanted:
            need_keys.append(r["client_key"])
            continue
        if i in skipped or cid not in wanted:
            continue
        channel, key = wanted[cid]
        if channel == CHANNEL_WHATSAPP:
            need_keys.append(key)
        else:
            need_recording.append(cid)
    return BatchResult(
        received=len(rows),
        need_recording=need_recording,
        duplicates_skipped=len(skipped),
        need_recording_keys=need_keys,
    )


def _aliases_wanting_recording(db: Session, device_id: str, aliases: dict[str, tuple[str, str]]) -> set[str]:
    """The aliased keys (whatsapp_merge.alias_targets) whose alias is on this
    device and whose kept call still wants its recording."""
    call_ids = {call_id for alias_device, call_id in aliases.values() if alias_device == device_id}
    if not call_ids:
        return set()
    wanting = {
        cid for (cid,) in db.query(models.Call.id).filter(
            models.Call.id.in_(call_ids),
            models.Call.duration_sec > 0,
            models.Call.recording_status.notin_(RECORDING_NOT_WANTED_STATUSES),
            wants_recording_sql(models.Call),
        )
    }
    return {key for key, (alias_device, call_id) in aliases.items()
            if alias_device == device_id and call_id in wanting}


def _stored_on_other_devices(db: Session, user_id: str, device_id: str, rows: list[dict]) -> set[int]:
    """Positions (in rows) of the sent calls already stored on another of the
    user's devices with the same client_call_id and started_at: the resend
    guard in receive_batch. Matched in the database, so the times compare as
    instants however they were written."""
    sent = values(
        column("i", Integer), column("client_call_id", String),
        column("started_at", DateTime(timezone=True)), name="sent",
    ).data([(i, r["client_call_id"], r["started_at"]) for i, r in enumerate(rows)])
    matches = (
        db.query(sent.c.i)
        .join(models.Call, (models.Call.client_call_id == sent.c.client_call_id)
              & (models.Call.started_at == sent.c.started_at))
        .filter(models.Call.user_id == user_id, models.Call.device_id != device_id)
    )
    return {i for (i,) in matches}


def _whatsapp_key_on_other_devices(db: Session, user_id: str, device_id: str, rows: list[dict]) -> set[int]:
    """Positions (in rows) of the sent WhatsApp calls whose client_key the
    user already has on a WhatsApp call on another of their device rows: the
    WhatsApp client_key guard in receive_batch."""
    keys = {r["client_key"] for r in rows if r["channel"] == CHANNEL_WHATSAPP and r["client_key"]}
    if not keys:
        return set()
    stored = {
        key for (key,) in db.query(models.Call.client_key).filter(
            models.Call.user_id == user_id,
            models.Call.device_id != device_id,
            models.Call.channel == CHANNEL_WHATSAPP,
            models.Call.client_key.in_(keys),
        ).distinct()
    }
    return {i for i, r in enumerate(rows) if r["channel"] == CHANNEL_WHATSAPP and r["client_key"] in stored}


def _same_call_key(row: Mapping[str, Any]) -> tuple[str, str]:
    return phone_key(row["phone_number"]), normalize_direction(row["direction"])


def _aware(t: datetime) -> datetime:
    # Only for comparing sent times with each other; a naive time is read as UTC.
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _same_call_stored(
    db: Session, user_id: str, device_id: str, rows: list[dict], skipped: set[int],
) -> set[int]:
    """Positions (in rows, ignoring those in skipped) of the sent calls that
    are the same real call as one the user already has under another
    (device_id, client_call_id), or as an earlier call in this batch: same
    phone_key, same type, start times at most DUPLICATE_WINDOW apart. The
    same-call guard in receive_batch. Phone calls only, matched only against
    phone calls.

    A sent call already stored on this device under its own client_call_id is
    never returned (it is a plain resend, left to ON CONFLICT and
    _gain_talk_time), nor is a call repeated in the batch with the same
    client_call_id."""
    # Phone calls only: WhatsApp calls are deduped by client_key.
    todo = [i for i in range(len(rows)) if i not in skipped and rows[i]["channel"] == CHANNEL_PHONE]
    if not todo:
        return set()

    # Stored calls near each sent call's time, found in the database (the
    # times compare as instants there, and ix_calls_user_started is used);
    # number and type are compared here, with the same helpers as everywhere.
    sent = values(
        column("i", Integer), column("started_at", DateTime(timezone=True)), name="sent",
    ).data([(i, rows[i]["started_at"]) for i in todo])
    nearby = (
        db.query(sent.c.i, models.Call.device_id, models.Call.client_call_id,
                 models.Call.phone_number, models.Call.direction)
        .join(models.Call, models.Call.started_at.between(
            sent.c.started_at - DUPLICATE_WINDOW, sent.c.started_at + DUPLICATE_WINDOW))
        .filter(models.Call.user_id == user_id, models.Call.channel == CHANNEL_PHONE)
    )
    own_resend, matches_stored = set(), set()
    for i, dev, cid, phone, direction in nearby:
        row = rows[i]
        if dev == device_id and cid == row["client_call_id"]:
            own_resend.add(i)
        elif _same_call_key(row) == (phone_key(phone), normalize_direction(direction)):
            matches_stored.add(i)
    dupes = matches_stored - own_resend

    # Within the batch: keep the first of each set of same calls.
    kept: dict[tuple[str, str], list[tuple[datetime, str]]] = {}
    for i in todo:
        if i in dupes:
            continue
        row = rows[i]
        t, cid = _aware(row["started_at"]), row["client_call_id"]
        earlier = kept.setdefault(_same_call_key(row), [])
        if i not in own_resend and any(
            other_cid != cid and abs(t - other_t) <= DUPLICATE_WINDOW for other_t, other_cid in earlier
        ):
            dupes.add(i)
        else:
            earlier.append((t, cid))
    return dupes


def _gain_talk_time(db: Session, device_id: str, rows: list[dict]) -> None:
    """Stored "not_needed" calls with no talk time that this batch resends with
    talk time: take the new duration, and mark them "pending" if they are
    incoming/outgoing or Cube-only WhatsApp calls (wants_recording; other types
    stay "not_needed"). Nothing else about the
    stored call changes, and a call stored as missed/rejected/blocked never does."""
    longest: dict[str, int] = {}  # a call sent twice in one batch: its longest duration
    for r in rows:
        if r["duration_sec"] > 0:
            cid = r["client_call_id"]
            longest[cid] = max(longest.get(cid, 0), r["duration_sec"])
    if not longest:
        return
    resent = values(
        column("client_call_id", String), column("duration_sec", Integer), name="resent",
    ).data(list(longest.items()))
    db.execute(
        update(models.Call)
        .where(
            models.Call.device_id == device_id,
            models.Call.client_call_id == resent.c.client_call_id,
            models.Call.recording_status == "not_needed",
            func.coalesce(models.Call.duration_sec, 0) == 0,
            ~is_no_recording_direction_sql(models.Call.direction),
        )
        .values(
            duration_sec=resent.c.duration_sec,
            recording_status=case(
                (wants_recording_sql(models.Call), "pending"), else_="not_needed",
            ),
        )
    )


# ---------- finding calls ----------

@dataclass(frozen=True)
class CallFilters:
    """Which calls to include. Every field is optional; None (or a blank
    search) means "don't filter on this"."""
    user_id: Optional[Union[str, uuid.UUID]] = None  # the agent
    direction: Optional[str] = None                   # exact value, any case
    search: Optional[str] = None                      # phone or contact substring
    start_date: Optional[datetime] = None             # inclusive; naive = IST
    end_date: Optional[datetime] = None               # inclusive; naive = IST
    channel: Optional[str] = None                     # 'phone' / 'whatsapp'
    outcome: Optional[str] = None                     # 'unanswered' (outgoing with 0 s)

    def apply(self, q: Query) -> Query:
        """Add these filters to a query that selects from calls.
        Raises ValidationFailed for a malformed user_id, an unknown channel
        or an unknown outcome."""
        if self.user_id:
            q = q.filter(models.Call.user_id == canonical_uuid(self.user_id, "user_id"))
        if self.direction:
            # Whole value, case-insensitive: "missed" matches "Missed" but not
            # "rejected" or " missed ". Both sides lowered by Postgres, so they agree.
            q = q.filter(func.lower(models.Call.direction) == func.lower(self.direction))
        if self.search and self.search.strip():
            # Escape LIKE wildcards so "%" or "_" in the search box match literally.
            term = self.search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{term}%"
            q = q.filter(or_(
                models.Call.phone_number.ilike(pattern, escape="\\"),
                models.Call.contact_name.ilike(pattern, escape="\\"),
            ))
        if self.start_date:
            q = q.filter(models.Call.started_at >= as_ist(self.start_date))
        if self.end_date:
            q = q.filter(models.Call.started_at <= as_ist(self.end_date))
        if self.channel:
            if self.channel not in CHANNELS:
                raise ValidationFailed(f"channel must be one of: {', '.join(CHANNELS)}")
            q = q.filter(models.Call.channel == self.channel)
        if self.outcome:
            if self.outcome not in OUTCOMES:
                raise ValidationFailed(f"outcome must be one of: {', '.join(OUTCOMES)}")
            if self.outcome == UNANSWERED_OUTCOME:
                q = q.filter(is_unanswered_sql(models.Call.direction, models.Call.duration_sec))
        return q


def filter_calls(
    db: Session,
    *,
    user_id: Optional[Union[str, uuid.UUID]] = None,
    direction: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    channel: Optional[str] = None,
    outcome: Optional[str] = None,
) -> Query:
    """Query of the calls matching the filters (unordered; add your own
    order_by / limit, or use list_calls for the dashboard's paging)."""
    filters = CallFilters(user_id, direction, search, start_date, end_date, channel, outcome)
    return filters.apply(db.query(models.Call))


def count_calls(db: Session, filters: CallFilters) -> int:
    return filters.apply(db.query(models.Call)).order_by(None).count()


def call_order(sort_by: Optional[str] = None, sort_dir: Optional[str] = None) -> list:
    """ORDER BY for a calls query. Default (and fallback for an unknown column)
    is newest first; sort_dir is "asc" or anything else for descending. Ties:
    equal durations newest first, then id, so paging is stable."""
    column = SORTABLE_CALL_COLUMNS.get(sort_by, models.Call.started_at)
    ordering = column.asc() if sort_dir == "asc" else column.desc()
    order = [ordering, models.Call.id]
    if column is not models.Call.started_at:
        order.insert(1, models.Call.started_at.desc())  # equal durations: newest first
    return order


def list_calls(
    db: Session,
    filters: CallFilters,
    *,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
    sort_by: Optional[str] = None,
    sort_dir: Optional[str] = None,
) -> tuple[list[models.Call], int]:
    """One page of matching calls (each with .user loaded) and the total
    number of matching calls, ignoring limit/offset."""
    if not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValidationFailed(f"limit must be between 1 and {MAX_PAGE_SIZE}")
    if offset < 0:
        raise ValidationFailed("offset must not be negative")

    q = filters.apply(db.query(models.Call))
    total = q.order_by(None).count()
    # joinedload pulls each call's user and device in the same query (no N+1
    # for agent_name and recording_state).
    rows = (
        q.options(joinedload(models.Call.user), joinedload(models.Call.device))
        .order_by(*call_order(sort_by, sort_dir))
        .limit(limit)
        .offset(offset)
        .all()
    )
    return rows, total


# ---------- recording state shown on the dashboard ----------

# What the dashboard's Recording column shows (CallOut.recording_state):
RECORDING_UPLOADED = "uploaded"          # the player
RECORDING_PENDING = "pending"            # "Pending": still expected
RECORDING_NONE_EXPECTED = "no_recording" # "No recording": won't come
RECORDING_NOT_FOUND = "not_found"
RECORDING_TOO_LARGE = "too_large"
RECORDING_NO_BADGE = "none"              # nothing to show: no talk time / missed
RECORDING_WITHHELD = RECORDING_WITHHELD_STATUS  # "Recording withheld — call not confirmed": no player
# A WhatsApp call's Cube recording counts as on its way this long after the call ends.
WHATSAPP_PENDING_FOR = timedelta(minutes=30)


def _whatsapp_recording_on(call: models.Call) -> bool:
    sources = call.device.recording_sources if call.device is not None else None
    return bool(isinstance(sources, dict) and sources.get("whatsapp_recording") is True)


def recording_state(call: models.Call, now: datetime) -> str:
    """The call's recording as the dashboard shows it.

    Phone calls, from recording_status as before: none (not_needed, or a
    missed/rejected/blocked call without audio), not_found, too_large,
    uploaded, else pending.

    WhatsApp calls: uploaded always plays. Unanswered (no talk time, or
    missed/rejected/blocked): none. too_large and withheld (a Cube-only
    call's audio, not stored: no confirmed call) stay. Otherwise "pending" only
    while it can still come: the call's device reports WhatsApp recording on
    (recording_sources.whatsapp_recording) and the call ended less than
    WHATSAPP_PENDING_FOR ago; after that, "no_recording". (The backend never
    hears that Cube made no recording, so a WhatsApp call would otherwise be
    pending forever.)
    """
    status = call.recording_status
    if status == "uploaded":
        return RECORDING_UPLOADED
    if call.channel != CHANNEL_WHATSAPP:
        if status == "not_needed" or is_no_recording_direction(call.direction):
            return RECORDING_NO_BADGE
        if status in (RECORDING_NOT_FOUND, RECORDING_TOO_LARGE):
            return status
        return RECORDING_PENDING
    duration = call.duration_sec or 0
    if duration <= 0 or is_no_recording_direction(call.direction):
        return RECORDING_NO_BADGE
    if status in (RECORDING_TOO_LARGE, RECORDING_WITHHELD):
        return status
    if (status in (None, "pending") and call.started_at is not None and _whatsapp_recording_on(call)
            and now - (call.started_at + timedelta(seconds=duration)) < WHATSAPP_PENDING_FOR):
        return RECORDING_PENDING
    return RECORDING_NONE_EXPECTED


# ---------- CSV export ----------

def csv_safe(value: str) -> str:
    # Stop Excel from running a cell as a formula (CSV injection).
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def export_row(call: models.Call, agent_name: Optional[str]) -> list[str]:
    started = call.started_at.astimezone(IST).strftime("%Y-%m-%d %H:%M") if call.started_at else ""
    name = call.contact_name or "Unknown"
    contact = f"{name} ({call.phone_number})" if call.phone_number else name
    sec = max(call.duration_sec or 0, 0)
    # Every cell goes through csv_safe: direction (and anything else) can come
    # straight from the phone app.
    return [csv_safe(cell) for cell in (
        started,
        agent_name or "",
        contact,
        call.direction or "",
        f"{sec // 60}:{sec % 60:02d}",
        "Yes" if call.recording_status == "uploaded" else "No",
        call.channel or CHANNEL_PHONE,
        call.contact_name or "",
        call_outcome(call.direction, call.duration_sec),
    )]


def export_csv(db: Session, filters: CallFilters) -> Iterator[str]:
    """Every matching call as CSV text (header row first, newest call first),
    yielded EXPORT_CHUNK rows at a time. No BOM: that's for the caller.

    Reads through a server-side cursor, so the whole result is never in
    memory; db must stay open until the iterator is exhausted.
    """
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(EXPORT_HEADER)
    q = (
        filters.apply(db.query(models.Call, models.User.name))
        .outerjoin(models.User, models.User.id == models.Call.user_id)
        .order_by(*call_order())
        .yield_per(EXPORT_CHUNK)
    )
    for i, (call, agent_name) in enumerate(q, start=1):
        writer.writerow(export_row(call, agent_name))
        if i % EXPORT_CHUNK == 0:
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate(0)
    yield buf.getvalue()
