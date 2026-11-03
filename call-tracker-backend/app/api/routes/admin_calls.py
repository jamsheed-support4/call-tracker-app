import csv
import io
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app import models
from app.api.deps import get_db, require_admin, require_uuid
from app.core.constants import IST
from app.db.session import SessionLocal
from app.schemas.calls import CallOut, CallPage

router = APIRouter()


# ---------- what the admin dashboard will call ----------


# The /admin/calls WHERE clause, shared with the CSV export so both always match.
def filter_calls(
    q,
    user_id: Optional[str] = None,
    direction: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
):
    if user_id:
        q = q.filter(models.Call.user_id == require_uuid(user_id, "user_id"))
    if direction:
        q = q.filter(models.Call.direction == direction)
    if search and search.strip():
        # Escape LIKE wildcards so "%" or "_" in the search box match literally.
        term = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{term}%"
        q = q.filter(or_(
            models.Call.phone_number.ilike(pattern, escape="\\"),
            models.Call.contact_name.ilike(pattern, escape="\\"),
        ))
    if start_date:
        if start_date.tzinfo is None:
            start_date = start_date.replace(tzinfo=IST)
        q = q.filter(models.Call.started_at >= start_date)
    if end_date:
        if end_date.tzinfo is None:
            end_date = end_date.replace(tzinfo=IST)
        q = q.filter(models.Call.started_at <= end_date)
    return q


# Columns the dashboard table may sort by; anything else falls back to the default.
SORTABLE_CALL_COLUMNS = {
    "started_at": models.Call.started_at,
    "duration_sec": models.Call.duration_sec,
}


@router.get("/admin/calls", response_model=CallPage)
def list_calls(
    user_id: Optional[str] = None,
    direction: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    sort_by: Optional[str] = None,
    sort_dir: Optional[str] = None,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    q = filter_calls(db.query(models.Call), user_id, direction, search, start_date, end_date)

    total = q.order_by(None).count()

    # Default (and fallback for unknown values) is newest-first; id keeps paging stable on ties.
    column = SORTABLE_CALL_COLUMNS.get(sort_by, models.Call.started_at)
    ordering = column.asc() if sort_dir == "asc" else column.desc()
    order = [ordering, models.Call.id]
    if column is not models.Call.started_at:
        order.insert(1, models.Call.started_at.desc())  # equal durations: newest first

    # joinedload pulls each call's user in the same query (no N+1 for agent_name).
    rows = (
        q.options(joinedload(models.Call.user))
        .order_by(*order)
        .limit(limit)
        .offset(offset)
        .all()
    )
    items = [
        CallOut.model_validate(c).model_copy(
            update={"agent_name": c.user.name if c.user else None}
        )
        for c in rows
    ]
    return CallPage(items=items, total=total)


EXPORT_HEADER = ["Date & time (IST)", "Agent", "Phone/Contact", "Direction", "Duration", "Recording"]
EXPORT_CHUNK = 500  # rows fetched from the DB (and written out) at a time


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


# Same filters as /admin/calls, no pagination: every matching call as a CSV download.
@router.get("/admin/calls/export")
def export_calls(
    user_id: Optional[str] = None,
    direction: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    filters = (user_id, direction, search, start_date, end_date)
    if filter_calls(db.query(models.Call), *filters).order_by(None).count() == 0:
        return Response(status_code=204)  # nothing to export; the dashboard says so

    def generate():
        # Own session: the stream outlives the request's dependencies.
        stream_db = SessionLocal()
        try:
            buf = io.StringIO()
            writer = csv.writer(buf)
            buf.write("﻿")  # UTF-8 BOM so Excel reads names/Unicode correctly
            writer.writerow(EXPORT_HEADER)
            q = (
                filter_calls(stream_db.query(models.Call, models.User.name), *filters)
                .outerjoin(models.User, models.User.id == models.Call.user_id)
                .order_by(models.Call.started_at.desc(), models.Call.id)
                .yield_per(EXPORT_CHUNK)  # server-side cursor: never the whole result in memory
            )
            for i, (call, agent_name) in enumerate(q, start=1):
                writer.writerow(export_row(call, agent_name))
                if i % EXPORT_CHUNK == 0:
                    yield buf.getvalue()
                    buf.seek(0)
                    buf.truncate(0)
            yield buf.getvalue()
        finally:
            stream_db.close()

    filename = f"calls_{datetime.now(IST).date().isoformat()}.csv"
    return StreamingResponse(
        generate(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
