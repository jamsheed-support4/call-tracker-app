"""Agent health (/admin/health): status, offline history, recording coverage
and specific issues per active agent.

Takes a DB session and plain values (dates as datetime, ids as UUID), never
FastAPI types. agent_health() works for any date range and agent, so a daily
report or an insights job can call it directly.

Coverage is counted over the calls in [since, until), separately for phone
calls (the original fields) and WhatsApp calls (whatsapp_*): a phone that
doesn't record WhatsApp calls must not look like it is losing phone recordings.

Status (agent_status_service) is always computed live as of `now`, whatever
the range: Online / Offline inside office hours, Off hours outside them,
Never synced if the phone never contacted the server. The *_today and *_7d
offline numbers come from the 30-minute status checks and offline episodes.

Nothing after `now` is counted: calls a wrong phone clock dated in the future
stay out of coverage and last_call_at. Stored data is not changed.
"""
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import and_, false, func, or_
from sqlalchemy.orm import Session

from app import models
from app.core import clock, config, office_hours
from app.core.constants import ANSWERED_DIRECTIONS, CHANNEL_PHONE, CHANNEL_WHATSAPP, IST, as_ist
from app.services import agent_status_service as status_svc
from app.core.constants import MAX_TRIM_FAILURES, RECORDING_WITHHELD_STATUS
from app.services.health_issues import (
    CUBE_OVERRUN_DAYS, CUBE_OVERRUN_TRIM_SEC, GOOD_COVERAGE, Issue, IssueInput, build_issues,
    missing_permission_keys, permission_list,
)

DEFAULT_DAYS = 7
MAX_DAYS = 90
WEEK = timedelta(days=7)

RECORDING_GRACE = timedelta(hours=1)  # a pending call this fresh is still uploading, not missing
# A WhatsApp call's Cube recording is still on its way this long after the call
# ends (same rule as call_service.recording_state's "pending").
WHATSAPP_GRACE = timedelta(minutes=30)


def recording_badge(answered: int, recordings: int) -> str:
    if answered == 0:
        return "no_calls"
    if recordings == 0:
        return "none"
    return "good" if recordings / answered >= GOOD_COVERAGE else "low"


@dataclass
class CheckPoint:
    slot_at: datetime  # IST
    status: str        # online / offline / never_synced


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
    last_synced_at: Optional[datetime]  # last seen: heartbeat / batch / upload, else newest call received (IST)
    last_call_at: Optional[datetime]    # newest call start time (IST), either channel
    # Live status (see agent_status_service).
    status: str = status_svc.NEVER_SYNCED  # online / offline / off_hours / never_synced
    offline_since: Optional[datetime] = None  # Offline only: last seen (IST)
    app_active: bool = False            # seen < OFFLINE_AFTER_MINUTES ago (meaningful off hours)
    # From the status checks / offline episodes (office time only).
    offline_count_today: int = 0
    offline_minutes_today: int = 0
    offline_count_7d: int = 0
    online_rate_7d: Optional[float] = None  # online ÷ checks in 7 days (0..1); None if no checks
    calls_after_hours_7d: int = 0       # answered phone calls outside office hours, 7 days
    checks_today: list[CheckPoint] = field(default_factory=list)
    # The same coverage numbers for WhatsApp calls (the fields above are phone only).
    whatsapp_answered_calls: int = 0
    whatsapp_recordings: int = 0
    whatsapp_missing: int = 0
    whatsapp_uploading: int = 0
    whatsapp_coverage: Optional[float] = None
    whatsapp_recording_badge: str = "no_calls"
    # What the active phone last reported in its heartbeat; None if never.
    recording_sources: Optional[dict] = None
    app_version: Optional[str] = None
    contacts_permission: Optional[bool] = None  # None: never reported (older app)
    # The active phone's device_status (app v1.3.3+); android_version / model /
    # manufacturer may also come from pairing. None = never reported.
    app_build: Optional[int] = None
    android_version: Optional[str] = None
    sdk_int: Optional[int] = None
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    permissions: Optional[list[dict]] = None  # [{key, granted, label}], known keys first, then A-Z
    missing_permissions: list[str] = field(default_factory=list)  # keys reported false
    device_status_at: Optional[datetime] = None
    issues: list[Issue] = field(default_factory=list)


@dataclass
class HealthResult:
    generated_at: datetime  # `now`, IST
    office_hours_now: bool  # is `now` inside office hours
    offline_after_minutes: int
    today_slots: list[datetime]  # today's status-check slots (IST); empty on a day off
    agents: list[AgentHealth]
    # Today's office hours as {"start", "end"} (IST); None on a day off.
    office_hours_today: Optional[dict] = None


def _ist(dt: Optional[datetime]) -> Optional[datetime]:
    return dt.astimezone(IST) if dt else None


def _offline_stats(db: Session, agent_ids: list[str], now: datetime) -> dict[str, dict]:
    """offline_count_today / minutes_today / count_7d, online_rate_7d and
    today's check points, per agent."""
    stats: dict[str, dict] = defaultdict(lambda: dict(
        offline_count_today=0, offline_minutes_today=0, offline_count_7d=0,
        online_rate_7d=None, checks_today=[]))
    if not agent_ids:
        return stats
    day_start = datetime.combine(office_hours.local_date(now), datetime.min.time(), office_hours.tz())

    E = models.AgentOfflineEpisode
    for ep in db.query(E).filter(E.agent_id.in_(agent_ids), E.detected_at >= now - WEEK).all():
        s = stats[ep.agent_id]
        s["offline_count_7d"] += 1
        if ep.detected_at >= day_start:
            s["offline_count_today"] += 1
            s["offline_minutes_today"] += (
                ep.duration_minutes if ep.ended_at is not None else status_svc.episode_minutes(ep, now))

    C = models.AgentStatusCheck
    rates = (
        db.query(C.agent_id,
                 func.count(C.id).filter(C.status.in_((status_svc.ONLINE, status_svc.OFFLINE))),
                 func.count(C.id).filter(C.status == status_svc.ONLINE))
        .filter(C.agent_id.in_(agent_ids), C.slot_at >= now - WEEK)
        .group_by(C.agent_id).all()
    )
    for agent_id, total, online in rates:
        stats[agent_id]["online_rate_7d"] = round(online / total, 4) if total else None
    for c in (db.query(C).filter(C.agent_id.in_(agent_ids), C.slot_at >= day_start)
              .order_by(C.slot_at).all()):
        stats[c.agent_id]["checks_today"].append(CheckPoint(_ist(c.slot_at), c.status))
    return stats


def _cube_overrun_counts(db: Session, agent_ids: list[str], now: datetime) -> dict[str, tuple[int, int]]:
    """Per agent, on their active device, WhatsApp calls of the last
    CUBE_OVERRUN_DAYS days: (recordings trimmed by more than
    CUBE_OVERRUN_TRIM_SEC, recordings withheld)."""
    if not agent_ids:
        return {}
    Call, Rec, Device = models.Call, models.Recording, models.Device
    trimmed = (Rec.source_duration_sec - Rec.stored_duration_sec) > CUBE_OVERRUN_TRIM_SEC
    rows = (
        db.query(Call.user_id,
                 func.count(Call.id).filter(trimmed),
                 # Withheld as "No confirmed call"; not after failed trims (not Cube over-recording).
                 func.count(Call.id).filter(Call.recording_status == RECORDING_WITHHELD_STATUS,
                                            func.coalesce(Call.recording_trim_failures, 0) < MAX_TRIM_FAILURES))
        .join(Device, Device.id == Call.device_id)
        .outerjoin(Rec, Rec.call_id == Call.id)
        .filter(Call.user_id.in_(agent_ids), Device.deactivated_at.is_(None),
                Call.channel == CHANNEL_WHATSAPP,
                Call.started_at >= now - timedelta(days=CUBE_OVERRUN_DAYS), Call.started_at <= now)
        .group_by(Call.user_id)
        .all()
    )
    return {user_id: (t, w) for user_id, t, w in rows}


def agent_health(
    db: Session,
    *,
    since: datetime,
    until: Optional[datetime] = None,
    agent_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
) -> HealthResult:
    """Health of every active agent (or just `agent_id`), sorted by name.
    Naive datetimes are India time. Aggregation is one grouped query plus the
    status-check / episode lookups."""
    Call = models.Call
    now = now or clock.now()
    not_future = Call.started_at <= now
    in_range = (Call.started_at >= as_ist(since)) & not_future
    if until is not None:
        in_range = in_range & (Call.started_at < as_ist(until))
    days = max(1, round(((as_ist(until) if until else now) - as_ist(since)) / timedelta(days=1)))
    answered_direction = func.lower(func.trim(Call.direction)).in_(ANSWERED_DIRECTIONS) & (Call.duration_sec > 0)
    # Answered = incoming/outgoing with talk time. Only these expect a recording,
    # so only these form the coverage denominator (and numerator).
    answered_any = in_range & answered_direction
    uploading = (Call.recording_status == "pending") & (Call.created_at >= now - RECORDING_GRACE)

    def coverage_columns(channel: str, prefix: str) -> list:
        answered = answered_any & (Call.channel == channel)
        return [
            func.count(Call.id).filter(answered, ~uploading).label(f"{prefix}answered"),
            func.count(Call.id).filter(answered, Call.recording_status == "uploaded").label(f"{prefix}recordings"),
            func.count(Call.id).filter(answered, uploading).label(f"{prefix}uploading"),
        ]

    # WhatsApp: a call without a recording counts against coverage (missing)
    # only when one was expected: its own device reports whatsapp_recording on,
    # and it ended more than WHATSAPP_GRACE ago (before that it is uploading).
    # Calls the dashboard shows as "No recording" (device not recording
    # WhatsApp) are left out of coverage; uploaded calls always count.
    wa_answered = answered_any & (Call.channel == CHANNEL_WHATSAPP)
    wa_uploaded = Call.recording_status == "uploaded"
    recording_on = func.coalesce(models.Device.recording_sources["whatsapp_recording"].astext == "true", false())
    ended_at = Call.started_at + func.make_interval(0, 0, 0, 0, 0, 0, func.coalesce(Call.duration_sec, 0))
    wa_expected = wa_answered & ~wa_uploaded & recording_on
    wa_settled = ended_at < now - WHATSAPP_GRACE
    whatsapp_coverage_columns = [
        func.count(Call.id).filter(wa_answered, or_(wa_uploaded, recording_on & wa_settled)).label("wa_answered"),
        func.count(Call.id).filter(wa_answered, wa_uploaded).label("wa_recordings"),
        func.count(Call.id).filter(wa_expected, ~wa_settled).label("wa_uploading"),
    ]

    # Answered phone calls in the last 7 days that started outside every office window.
    windows = office_hours.windows_between(now - WEEK, now)
    in_office = or_(*[and_(Call.started_at >= s, Call.started_at < e) for s, e in windows]) if windows else false()
    after_hours = (Call.started_at >= now - WEEK) & not_future & answered_direction \
        & (Call.channel == CHANNEL_PHONE) & ~in_office

    per_user = (
        db.query(
            Call.user_id.label("user_id"),
            *coverage_columns(CHANNEL_PHONE, ""),
            *whatsapp_coverage_columns,
            func.max(Call.started_at).filter(not_future).label("last_call_at"),
            func.count(Call.id).filter(in_range, Call.channel == CHANNEL_PHONE).label("phone_any"),
            func.count(Call.id).filter(in_range, Call.recording_status == "too_large").label("too_large"),
            func.count(Call.id).filter(in_range, Call.channel == CHANNEL_WHATSAPP).label("wa_any"),
            func.count(Call.id).filter(in_range, Call.channel == CHANNEL_WHATSAPP,
                                       Call.recording_status == "uploaded").label("wa_uploaded_any"),
            func.count(Call.id).filter(after_hours).label("after_hours"),
        )
        # Each call's own device row: its last whatsapp_recording report (1:1, counts unchanged).
        .outerjoin(models.Device, models.Device.id == Call.device_id)
        .group_by(Call.user_id)
        .subquery()
    )
    active_phone = status_svc.active_phone_subquery(db)

    def n(col):
        return func.coalesce(col, 0)

    q = (
        db.query(
            models.User.id,
            models.User.name,
            models.User.created_at,
            n(per_user.c.answered).label("answered"),
            n(per_user.c.recordings).label("recordings"),
            n(per_user.c.uploading).label("uploading"),
            n(per_user.c.wa_answered).label("wa_answered"),
            n(per_user.c.wa_recordings).label("wa_recordings"),
            n(per_user.c.wa_uploading).label("wa_uploading"),
            n(per_user.c.phone_any).label("phone_any"),
            n(per_user.c.too_large).label("too_large"),
            n(per_user.c.wa_any).label("wa_any"),
            n(per_user.c.wa_uploaded_any).label("wa_uploaded_any"),
            n(per_user.c.after_hours).label("after_hours"),
            active_phone.c.recording_sources,
            active_phone.c.app_version,
            active_phone.c.contacts_permission,
            active_phone.c.app_build,
            active_phone.c.android_version,
            active_phone.c.sdk_int,
            active_phone.c.manufacturer,
            active_phone.c.model,
            active_phone.c.permissions,
            active_phone.c.device_status_at,
            active_phone.c.last_seen_at,
            per_user.c.last_call_at,
        )
        .outerjoin(per_user, per_user.c.user_id == models.User.id)
        .outerjoin(active_phone, active_phone.c.user_id == models.User.id)
        .filter(models.User.role == "agent", models.User.is_active.is_(True))
    )
    if agent_id is not None:
        q = q.filter(models.User.id == str(agent_id))

    rows = q.order_by(models.User.name).all()
    offline = _offline_stats(db, [r.id for r in rows], now)
    cube_overrun = _cube_overrun_counts(db, [r.id for r in rows], now)
    agents = []
    for r in rows:
        # An upload counted for a call that is (oddly) not "expected" can't push coverage past 100%.
        recordings = min(r.recordings, r.answered)
        wa_recordings = min(r.wa_recordings, r.wa_answered)
        st = status_svc.agent_status(r.last_seen_at, now)
        o = offline[r.id]
        missing_permissions = missing_permission_keys(r.permissions, r.recording_sources)
        issues = build_issues(IssueInput(
            status=st.status, last_seen_at=r.last_seen_at, agent_created_at=r.created_at,
            offline_count_today=o["offline_count_today"], offline_minutes_today=o["offline_minutes_today"],
            days=days, answered_calls=r.answered, recordings=recordings,
            missing=r.answered - recordings, phone_calls_any=r.phone_any, too_large=r.too_large,
            whatsapp_calls_any=r.wa_any, whatsapp_uploaded_any=r.wa_uploaded_any,
            recording_sources=r.recording_sources, app_version=r.app_version,
            contacts_permission=r.contacts_permission, missing_permissions=missing_permissions,
            cube_trimmed_long=cube_overrun.get(r.id, (0, 0))[0],
            cube_withheld=cube_overrun.get(r.id, (0, 0))[1],
        ), now)
        agents.append(AgentHealth(
            user_id=r.id,
            name=r.name,
            answered_calls=r.answered,
            recordings=recordings,
            missing=r.answered - recordings,
            uploading=r.uploading,
            coverage=round(recordings / r.answered, 4) if r.answered else None,
            recording_badge=recording_badge(r.answered, recordings),
            last_synced_at=_ist(r.last_seen_at),
            last_call_at=_ist(r.last_call_at),
            status=st.status,
            offline_since=_ist(st.offline_since),
            app_active=st.app_active,
            calls_after_hours_7d=r.after_hours,
            **o,
            whatsapp_answered_calls=r.wa_answered,
            whatsapp_recordings=wa_recordings,
            whatsapp_missing=r.wa_answered - wa_recordings,
            whatsapp_uploading=r.wa_uploading,
            whatsapp_coverage=round(wa_recordings / r.wa_answered, 4) if r.wa_answered else None,
            whatsapp_recording_badge=recording_badge(r.wa_answered, wa_recordings),
            recording_sources=r.recording_sources,
            app_version=r.app_version,
            contacts_permission=r.contacts_permission,
            app_build=r.app_build,
            android_version=r.android_version,
            sdk_int=r.sdk_int,
            manufacturer=r.manufacturer,
            model=r.model,
            permissions=permission_list(r.permissions),
            missing_permissions=missing_permissions,
            device_status_at=_ist(r.device_status_at),
            issues=issues,
        ))
    today = office_hours.local_date(now)
    window = office_hours.office_window(today)
    return HealthResult(
        generated_at=now.astimezone(IST),
        office_hours_now=office_hours.is_office_time(now),
        offline_after_minutes=config.office_settings.offline_after_minutes,
        today_slots=[_ist(s) for s in office_hours.check_slots(today)],
        agents=agents,
        office_hours_today={"start": _ist(window[0]), "end": _ist(window[1])} if window else None,
    )


def health_report(
    db: Session,
    days: int = DEFAULT_DAYS,
    *,
    agent_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
) -> HealthResult:
    """What /admin/health shows: coverage over the last `days` days up to now."""
    now = now or clock.now()
    return agent_health(db, since=now - timedelta(days=days), agent_id=agent_id, now=now)
