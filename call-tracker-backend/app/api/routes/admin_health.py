from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db, require_admin
from app.core.constants import ANSWERED_DIRECTIONS, IST
from app.schemas.health import AgentHealth, HealthReport

router = APIRouter()


RECORDING_GRACE = timedelta(hours=1)  # a pending call this fresh is still uploading, not missing
GOOD_COVERAGE = 0.8
STALE_AFTER = timedelta(hours=24)
CRITICAL_AFTER = timedelta(hours=72)


def recording_badge(answered: int, recordings: int) -> str:
    if answered == 0:
        return "no_calls"
    if recordings == 0:
        return "none"
    return "good" if recordings / answered >= GOOD_COVERAGE else "low"


# "Last sync" is Devices.last_synced_at, written by /sync/heartbeat. For a phone that
# hasn't pinged yet, the newest call the server received (calls.created_at) stands in.
def sync_badge(last_synced_at: Optional[datetime], now: datetime) -> str:
    if last_synced_at is None:
        return "no_data"
    age = now - last_synced_at
    if age > CRITICAL_AFTER:
        return "critical"
    return "stale" if age >= STALE_AFTER else "active"


# Recording gaps + sync health per active agent. Aggregation is one grouped query.
@router.get("/admin/health", response_model=HealthReport)
def health_report(
    days: int = Query(default=7, ge=1, le=90),
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    Call = models.Call
    now = datetime.now(timezone.utc)
    window_start = now - timedelta(days=days)
    in_window = Call.started_at >= window_start
    # Answered = incoming/outgoing with talk time. Only these expect a recording,
    # so only these form the coverage denominator (and numerator).
    answered = (
        in_window
        & func.lower(func.trim(Call.direction)).in_(ANSWERED_DIRECTIONS)
        & (Call.duration_sec > 0)
    )
    uploading = (Call.recording_status == "pending") & (Call.created_at >= now - RECORDING_GRACE)

    per_user = (
        db.query(
            Call.user_id.label("user_id"),
            func.count(Call.id).filter(answered, ~uploading).label("answered"),
            func.count(Call.id).filter(answered, Call.recording_status == "uploaded").label("recordings"),
            func.count(Call.id).filter(answered, uploading).label("uploading"),
            func.max(Call.created_at).label("last_synced_at"),  # all time, not just the window
            func.max(Call.started_at).label("last_call_at"),
        )
        .group_by(Call.user_id)
        .subquery()
    )
    heartbeat = (
        db.query(
            models.Device.user_id.label("user_id"),
            func.max(models.Device.last_synced_at).label("last_heartbeat_at"),
        )
        .group_by(models.Device.user_id)
        .subquery()
    )
    rows = (
        db.query(
            models.User.id,
            models.User.name,
            func.coalesce(per_user.c.answered, 0).label("answered"),
            func.coalesce(per_user.c.recordings, 0).label("recordings"),
            func.coalesce(per_user.c.uploading, 0).label("uploading"),
            func.coalesce(heartbeat.c.last_heartbeat_at, per_user.c.last_synced_at).label("last_synced_at"),
            per_user.c.last_call_at,
        )
        .outerjoin(per_user, per_user.c.user_id == models.User.id)
        .outerjoin(heartbeat, heartbeat.c.user_id == models.User.id)
        .filter(models.User.role == "agent", models.User.is_active.is_(True))
        .order_by(models.User.name)
        .all()
    )

    def ist(dt: Optional[datetime]) -> Optional[datetime]:
        return dt.astimezone(IST) if dt else None

    agents = []
    for r in rows:
        # An upload counted for a call that is (oddly) not "expected" can't push coverage past 100%.
        recordings = min(r.recordings, r.answered)
        agents.append(AgentHealth(
            user_id=r.id,
            name=r.name,
            answered_calls=r.answered,
            recordings=recordings,
            missing=r.answered - recordings,
            uploading=r.uploading,
            coverage=round(recordings / r.answered, 4) if r.answered else None,
            recording_badge=recording_badge(r.answered, recordings),
            last_synced_at=ist(r.last_synced_at),
            last_call_at=ist(r.last_call_at),
            sync_badge=sync_badge(r.last_synced_at, now),
        ))
    return HealthReport(days=days, generated_at=now.astimezone(IST), agents=agents)
