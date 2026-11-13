"""Agent health (/admin/health): recording coverage and sync state per active agent.

Takes a DB session and plain values (dates as datetime, ids as UUID), never
FastAPI types. agent_health() works for any date range and agent, so a daily
report or an insights job can call it directly.

Coverage is counted over the calls in [since, until), separately for phone
calls (the original fields) and WhatsApp calls (whatsapp_*): a phone that
doesn't record WhatsApp calls must not look like it is losing phone recordings. Sync state (last sync,
last call, sync badge) is always the agent's state as of `now`, whatever the range.

Nothing after `now` is counted: calls a wrong phone clock dated in the future
stay out of coverage and last_call_at. Stored data is not changed.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app import models
from app.core.constants import ANSWERED_DIRECTIONS, CHANNEL_PHONE, CHANNEL_WHATSAPP, IST, as_ist

DEFAULT_DAYS = 7
MAX_DAYS = 90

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


# "Last sync" is the active device's last_synced_at, written by /sync/heartbeat. For a
# phone that hasn't pinged yet, the newest call received from it (calls.created_at)
# stands in.
def sync_badge(last_synced_at: Optional[datetime], now: datetime) -> str:
    if last_synced_at is None:
        return "no_data"
    age = now - last_synced_at
    if age > CRITICAL_AFTER:
        return "critical"
    return "stale" if age >= STALE_AFTER else "active"


@dataclass
class AgentHealth:
    user_id: str
    name: str
    answered_calls: int                 # calls in range that should have a recording
    recordings: int                     # of those, uploaded
    missing: int                        # answered_calls - recordings
    uploading: int                      # pending calls received within the grace period
    coverage: Optional[float]           # recordings ÷ answered_calls (0..1); None if none
    recording_badge: str                # good / low / none / no_calls
    last_synced_at: Optional[datetime]  # heartbeat, else newest call received (IST)
    last_call_at: Optional[datetime]    # newest call start time (IST), either channel
    sync_badge: str                     # active / stale / critical / no_data
    # The same coverage numbers for WhatsApp calls (the fields above are phone only).
    whatsapp_answered_calls: int = 0
    whatsapp_recordings: int = 0
    whatsapp_missing: int = 0
    whatsapp_uploading: int = 0
    whatsapp_coverage: Optional[float] = None
    whatsapp_recording_badge: str = "no_calls"
    # What the active phone last reported in its heartbeat; None if never.
    recording_sources: Optional[dict] = None


@dataclass
class HealthResult:
    generated_at: datetime  # `now`, IST
    agents: list[AgentHealth]


def _ist(dt: Optional[datetime]) -> Optional[datetime]:
    return dt.astimezone(IST) if dt else None


def agent_health(
    db: Session,
    *,
    since: datetime,
    until: Optional[datetime] = None,
    agent_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
) -> HealthResult:
    """Health of every active agent (or just `agent_id`), sorted by name.
    Naive datetimes are India time. Aggregation is one grouped query."""
    Call = models.Call
    now = now or datetime.now(timezone.utc)
    not_future = Call.started_at <= now
    in_range = (Call.started_at >= as_ist(since)) & not_future
    if until is not None:
        in_range = in_range & (Call.started_at < as_ist(until))
    # Answered = incoming/outgoing with talk time. Only these expect a recording,
    # so only these form the coverage denominator (and numerator).
    answered_any = (
        in_range
        & func.lower(func.trim(Call.direction)).in_(ANSWERED_DIRECTIONS)
        & (Call.duration_sec > 0)
    )
    uploading = (Call.recording_status == "pending") & (Call.created_at >= now - RECORDING_GRACE)

    def coverage_columns(channel: str, prefix: str) -> list:
        answered = answered_any & (Call.channel == channel)
        return [
            func.count(Call.id).filter(answered, ~uploading).label(f"{prefix}answered"),
            func.count(Call.id).filter(answered, Call.recording_status == "uploaded").label(f"{prefix}recordings"),
            func.count(Call.id).filter(answered, uploading).label(f"{prefix}uploading"),
        ]

    per_user = (
        db.query(
            Call.user_id.label("user_id"),
            *coverage_columns(CHANNEL_PHONE, ""),
            *coverage_columns(CHANNEL_WHATSAPP, "wa_"),
            func.max(Call.started_at).filter(not_future).label("last_call_at"),
        )
        .group_by(Call.user_id)
        .subquery()
    )
    # "Last sync" comes from the active phone only: a replaced phone's last
    # heartbeat or calls must not make the new one look alive.
    active_phone = (
        db.query(
            models.Device.user_id.label("user_id"),
            func.max(models.Device.last_synced_at).label("last_heartbeat_at"),
            func.max(Call.created_at).label("last_call_received_at"),  # all time, not just the range
            models.Device.recording_sources.label("recording_sources"),
        )
        .outerjoin(Call, Call.device_id == models.Device.id)
        .filter(models.Device.deactivated_at.is_(None))
        # One active device per user, so this adds no groups.
        .group_by(models.Device.user_id, models.Device.id)
        .subquery()
    )
    q = (
        db.query(
            models.User.id,
            models.User.name,
            func.coalesce(per_user.c.answered, 0).label("answered"),
            func.coalesce(per_user.c.recordings, 0).label("recordings"),
            func.coalesce(per_user.c.uploading, 0).label("uploading"),
            func.coalesce(per_user.c.wa_answered, 0).label("wa_answered"),
            func.coalesce(per_user.c.wa_recordings, 0).label("wa_recordings"),
            func.coalesce(per_user.c.wa_uploading, 0).label("wa_uploading"),
            active_phone.c.recording_sources,
            func.coalesce(active_phone.c.last_heartbeat_at, active_phone.c.last_call_received_at)
            .label("last_synced_at"),
            per_user.c.last_call_at,
        )
        .outerjoin(per_user, per_user.c.user_id == models.User.id)
        .outerjoin(active_phone, active_phone.c.user_id == models.User.id)
        .filter(models.User.role == "agent", models.User.is_active.is_(True))
    )
    if agent_id is not None:
        q = q.filter(models.User.id == str(agent_id))

    agents = []
    for r in q.order_by(models.User.name).all():
        # An upload counted for a call that is (oddly) not "expected" can't push coverage past 100%.
        recordings = min(r.recordings, r.answered)
        wa_recordings = min(r.wa_recordings, r.wa_answered)
        agents.append(AgentHealth(
            user_id=r.id,
            name=r.name,
            answered_calls=r.answered,
            recordings=recordings,
            missing=r.answered - recordings,
            uploading=r.uploading,
            coverage=round(recordings / r.answered, 4) if r.answered else None,
            recording_badge=recording_badge(r.answered, recordings),
            last_synced_at=_ist(r.last_synced_at),
            last_call_at=_ist(r.last_call_at),
            sync_badge=sync_badge(r.last_synced_at, now),
            whatsapp_answered_calls=r.wa_answered,
            whatsapp_recordings=wa_recordings,
            whatsapp_missing=r.wa_answered - wa_recordings,
            whatsapp_uploading=r.wa_uploading,
            whatsapp_coverage=round(wa_recordings / r.wa_answered, 4) if r.wa_answered else None,
            whatsapp_recording_badge=recording_badge(r.wa_answered, wa_recordings),
            recording_sources=r.recording_sources,
        ))
    return HealthResult(generated_at=now.astimezone(IST), agents=agents)


def health_report(
    db: Session,
    days: int = DEFAULT_DAYS,
    *,
    agent_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
) -> HealthResult:
    """What /admin/health shows: coverage over the last `days` days up to now."""
    now = now or datetime.now(timezone.utc)
    return agent_health(db, since=now - timedelta(days=days), agent_id=agent_id, now=now)
