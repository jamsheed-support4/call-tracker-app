import uuid
from dataclasses import asdict
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db, require_admin, require_uuid
from app.schemas.stats import StatsSummary
from app.services import stats_service
from app.services.errors import ValidationFailed

router = APIRouter()


@router.get("/admin/stats")
def stats(db: Session = Depends(get_db),admin: models.User = Depends(require_admin)):
    return stats_service.agent_totals(db)


# Dashboard-wide stats: all-time totals plus the last 14 days (India time).
@router.get("/admin/stats/summary", response_model=StatsSummary)
def stats_summary(db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    return StatsSummary(**asdict(stats_service.summary(db)))


# Missed-call callback report (rules in missed_callbacks.py, query in stats_service).
@router.get("/admin/stats/missed-callbacks")
def missed_callbacks_report(
    from_: Optional[datetime] = Query(default=None, alias="from"),
    to: Optional[datetime] = None,
    agent_id: Optional[str] = None,
    # Cases whose first missed call was on this channel; both when omitted.
    channel: Optional[Literal["phone", "whatsapp"]] = None,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    agent_uuid = uuid.UUID(require_uuid(agent_id, "agent_id")) if agent_id else None
    try:
        return stats_service.missed_callback_report(
            db, from_=from_, to=to, agent_id=agent_uuid, channel=channel)
    except ValidationFailed as e:
        raise HTTPException(status_code=400, detail=e.message) from e
