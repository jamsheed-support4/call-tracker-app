import uuid
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db, require_admin
from app.core import clock
from app.core.constants import IST, as_ist
from app.schemas.health import (
    AlertOut, AlertPage, AlertStatusFilter, CheckPoint, HealthReport, OfflineEpisodeOut,
    StatusHistory, UnreadCount,
)
from app.services import agent_service, agent_status_service, alert_service, health_service
from app.services.errors import NotFound

router = APIRouter()

HISTORY_DEFAULT_DAYS = 7
HISTORY_MAX_DAYS = 90


def _ist(dt: Optional[datetime]) -> Optional[datetime]:
    return dt.astimezone(IST) if dt else None


# Status, offline history, recording gaps and issues per active agent
# (rules in health_service / health_issues). Computed live on every request.
@router.get("/admin/health", response_model=HealthReport)
def health_report(
    days: int = Query(default=health_service.DEFAULT_DAYS, ge=1, le=health_service.MAX_DAYS),
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    result = health_service.health_report(db, days)
    return HealthReport(days=days, **asdict(result))


# Offline episodes and the 30-minute check timeline of one agent.
# from/to default to the last 7 days; naive datetimes are India time.
@router.get("/admin/agents/{agent_id}/status-history", response_model=StatusHistory)
def status_history(
    agent_id: uuid.UUID,
    from_: Optional[datetime] = Query(default=None, alias="from"),
    to: Optional[datetime] = None,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    now = clock.now()
    end = as_ist(to) if to else now
    start = as_ist(from_) if from_ else end - timedelta(days=HISTORY_DEFAULT_DAYS)
    if start >= end:
        raise HTTPException(status_code=422, detail="from must be before to")
    if end - start > timedelta(days=HISTORY_MAX_DAYS):
        raise HTTPException(status_code=422, detail=f"At most {HISTORY_MAX_DAYS} days at a time")
    try:
        agent_service.get_agent(db, agent_id)
    except NotFound as e:
        raise HTTPException(status_code=404, detail=e.message) from e
    h = agent_status_service.status_history(db, str(agent_id), start, end, now)
    return StatusHistory(
        agent_id=str(agent_id),
        start=_ist(start),
        end=_ist(end),
        episodes=[
            OfflineEpisodeOut(id=e.id, started_at=_ist(e.started_at), detected_at=_ist(e.detected_at),
                              ended_at=_ist(e.ended_at), duration_minutes=h.minutes[e.id])
            for e in h.episodes
        ],
        checks=[CheckPoint(slot_at=_ist(c.slot_at), status=c.status) for c in h.checks],
    )


# ---------- alerts ----------

@router.get("/admin/alerts", response_model=AlertPage)
def list_alerts(
    status: AlertStatusFilter = "open",
    agent_id: Optional[uuid.UUID] = None,
    from_: Optional[datetime] = Query(default=None, alias="from"),
    to: Optional[datetime] = None,
    limit: int = Query(default=alert_service.DEFAULT_PAGE_SIZE, ge=1, le=alert_service.MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    """Newest first. from/to filter when the alert was created; naive = India time."""
    rows, total = alert_service.list_alerts(
        db, status=status, agent_id=agent_id,
        since=as_ist(from_) if from_ else None, until=as_ist(to) if to else None,
        limit=limit, offset=offset,
    )
    items = [AlertOut(**{**asdict(r), "created_at": _ist(r.created_at),
                         "resolved_at": _ist(r.resolved_at), "read_at": _ist(r.read_at)})
             for r in rows]
    return AlertPage(items=items, total=total, unread=alert_service.unread_count(db))


@router.get("/admin/alerts/unread-count", response_model=UnreadCount)
def unread_count(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    return UnreadCount(unread=alert_service.unread_count(db))


@router.post("/admin/alerts/read-all", response_model=UnreadCount)
def read_all(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    alert_service.mark_all_read(db, clock.now())
    return UnreadCount(unread=alert_service.unread_count(db))


@router.post("/admin/alerts/{alert_id}/read", response_model=UnreadCount)
def read_one(
    alert_id: uuid.UUID,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    if not alert_service.mark_read(db, str(alert_id), clock.now()):
        raise HTTPException(status_code=404, detail="Alert not found")
    return UnreadCount(unread=alert_service.unread_count(db))
