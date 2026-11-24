from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db, require_admin
from app.core import clock
from app.core.constants import IST, recording_withheld_reason
from app.db.session import SessionLocal
from app.schemas.calls import CallOut, CallPage
from app.services import call_service
from app.services.call_service import CallFilters
from app.services.errors import ServiceError, ValidationFailed

router = APIRouter()

_STATUS = {ValidationFailed: 422}


def _http_error(e: ServiceError) -> HTTPException:
    return HTTPException(status_code=_STATUS[type(e)], detail=e.message)


# ---------- what the admin dashboard will call ----------


@router.get("/admin/calls", response_model=CallPage)
def list_calls(
    user_id: Optional[str] = None,
    direction: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    channel: Optional[Literal["phone", "whatsapp"]] = None,
    # Derived from direction + duration: 'unanswered' = outgoing with 0 s.
    outcome: Optional[Literal["unanswered"]] = None,
    limit: int = Query(default=call_service.DEFAULT_PAGE_SIZE, ge=1, le=call_service.MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
    sort_by: Optional[str] = None,
    sort_dir: Optional[str] = None,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    filters = CallFilters(user_id, direction, search, start_date, end_date, channel, outcome)
    try:
        rows, total = call_service.list_calls(
            db, filters, limit=limit, offset=offset, sort_by=sort_by, sort_dir=sort_dir,
        )
    except ServiceError as e:
        raise _http_error(e) from e
    now = clock.now()
    items = [
        CallOut.model_validate(c).model_copy(update={
            "agent_name": c.user.name if c.user else None,
            "recording_state": call_service.recording_state(c, now),
            "recording_reason": recording_withheld_reason(c.recording_status, c.recording_trim_failures),
        })
        for c in rows
    ]
    return CallPage(items=items, total=total)


# Same filters as /admin/calls, no pagination: every matching call as a CSV download.
@router.get("/admin/calls/export")
def export_calls(
    user_id: Optional[str] = None,
    direction: Optional[str] = None,
    search: Optional[str] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    channel: Optional[Literal["phone", "whatsapp"]] = None,
    # Derived from direction + duration: 'unanswered' = outgoing with 0 s.
    outcome: Optional[Literal["unanswered"]] = None,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    filters = CallFilters(user_id, direction, search, start_date, end_date, channel, outcome)
    try:
        if call_service.count_calls(db, filters) == 0:
            return Response(status_code=204)  # nothing to export; the dashboard says so
    except ServiceError as e:
        raise _http_error(e) from e

    def generate():
        # Own session: the stream outlives the request's dependencies.
        stream_db = SessionLocal()
        try:
            yield "﻿"  # UTF-8 BOM so Excel reads names/Unicode correctly
            yield from call_service.export_csv(stream_db, filters)
        finally:
            stream_db.close()

    filename = f"calls_{datetime.now(IST).date().isoformat()}.csv"
    return StreamingResponse(
        generate(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
