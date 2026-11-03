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
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Iterator, Mapping, Optional, Union

from sqlalchemy import Integer, String, column, func, or_, update, values
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Query, Session, joinedload

from app import models
from app.core.constants import IST, is_no_recording_direction, is_no_recording_direction_sql
from app.services.errors import Forbidden, NotFound, ValidationFailed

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

EXPORT_HEADER = ["Date & time (IST)", "Agent", "Phone/Contact", "Direction", "Duration", "Recording"]
EXPORT_CHUNK = 500  # rows fetched from the DB (and written out) at a time


def _uuid(value: Union[str, uuid.UUID], name: str) -> str:
    """Canonical form of an id; a malformed one is ValidationFailed (the API's 422),
    so it never reaches the database as an unhandled error."""
    try:
        return str(value if isinstance(value, uuid.UUID) else uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise ValidationFailed(f"{name} must be a valid UUID") from None


# ---------- sync from the phone ----------

# Most calls one /calls/batch may carry. The Android app sends one page of
# CallLogReader.DEFAULT_LIMIT (200) per request, so this is 10x headroom; it
# also keeps the INSERT well under Postgres's bind-parameter limit.
MAX_BATCH_CALLS = 2000
BATCH_TOO_LARGE = (
    f"Too many calls in one batch: send at most {MAX_BATCH_CALLS} per request"
)

# Stored statuses that mean "we still want this call's recording".
NO_RECORDING_WANTED = ("uploaded", "not_needed")


@dataclass
class BatchResult:
    received: int               # calls sent in the batch (not how many were new)
    need_recording: list[str]   # client_call_ids whose recording we still want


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
        "contact_name": call.get("contact_name"),
        "direction": call["direction"],
        "started_at": call["started_at"],
        "duration_sec": duration,
        "recording_status": "pending" if duration > 0 else "not_needed",
    }


def receive_batch(
    db: Session,
    user_id: str,
    device_id: str,
    calls: Iterable[Mapping[str, Any]],
) -> BatchResult:
    """Store calls synced from one of user_id's devices. Commits once.

    Each call is a mapping with client_call_id, direction, started_at and
    optionally phone_number, contact_name, duration_sec. Calls are filed under
    user_id (the authenticated user), never under anything the phone claims.

    Safe to resend: a call this device already sent (same client_call_id) is
    not stored again and keeps its first version (uq_device_call + ON CONFLICT
    DO NOTHING), with one exception: a stored call that had no talk time
    ("not_needed") and is resent with talk time gets that duration and becomes
    "pending", i.e. its recording is wanted.

    need_recording is read from the stored rows after that, in batch order:
    every sent call whose recording is still wanted (pending / not_found).
    """
    calls = list(calls)
    if len(calls) > MAX_BATCH_CALLS:
        raise ValidationFailed(BATCH_TOO_LARGE)

    # Calls may only be filed under one of the caller's own devices.
    device_id = _uuid(device_id, "device_id")
    user_id = _uuid(user_id, "user_id")
    owner = db.query(models.Device.user_id).filter(models.Device.id == device_id).scalar()
    if owner is None:
        raise NotFound(DEVICE_NOT_FOUND)
    if owner != user_id:
        raise Forbidden(DEVICE_NOT_YOURS)

    rows = [_call_row(device_id, user_id, c) for c in calls]
    if not rows:
        return BatchResult(received=0, need_recording=[])

    stmt = pg_insert(models.Call).values(rows).on_conflict_do_nothing(constraint="uq_device_call")
    db.execute(stmt)
    _gain_talk_time(db, device_id, rows)
    db.commit()

    client_ids = [r["client_call_id"] for r in rows]
    wanted = {
        cid for (cid,) in db.query(models.Call.client_call_id).filter(
            models.Call.device_id == device_id,
            models.Call.client_call_id.in_(client_ids),
            models.Call.recording_status.notin_(NO_RECORDING_WANTED),
        )
    }
    return BatchResult(
        received=len(rows),
        need_recording=[cid for cid in client_ids if cid in wanted],
    )


def _gain_talk_time(db: Session, device_id: str, rows: list[dict]) -> None:
    """Stored "not_needed" calls that this batch resends with talk time: take
    the new duration and mark them "pending". Nothing else about the stored
    call changes, and a call stored as missed/rejected/blocked never does."""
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
            ~is_no_recording_direction_sql(models.Call.direction),
        )
        .values(duration_sec=resent.c.duration_sec, recording_status="pending")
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

    def apply(self, q: Query) -> Query:
        """Add these filters to a query that selects from calls."""
        if self.user_id:
            q = q.filter(models.Call.user_id == _uuid(self.user_id, "user_id"))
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
            q = q.filter(models.Call.started_at >= _as_ist(self.start_date))
        if self.end_date:
            q = q.filter(models.Call.started_at <= _as_ist(self.end_date))
        return q


def _as_ist(value: datetime) -> datetime:
    return value.replace(tzinfo=IST) if value.tzinfo is None else value


def filter_calls(
    db: Session,
    *,
    user_id: Optional[Union[str, uuid.UUID]] = None,
    direction: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
) -> Query:
    """Query of the calls matching the filters (unordered; add your own
    order_by / limit, or use list_calls for the dashboard's paging)."""
    filters = CallFilters(user_id, direction, search, start_date, end_date)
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
    # joinedload pulls each call's user in the same query (no N+1 for agent_name).
    rows = (
        q.options(joinedload(models.Call.user))
        .order_by(*call_order(sort_by, sort_dir))
        .limit(limit)
        .offset(offset)
        .all()
    )
    return rows, total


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
