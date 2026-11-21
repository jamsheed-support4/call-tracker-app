"""Agent status (Online / Offline / Off hours / Never synced), "last seen", and
offline episodes.

- Last seen = the active phone's devices.last_synced_at, stamped by
  /sync/heartbeat, /calls/batch and /recordings/upload (any hour, any day).
  A phone that has never stamped it falls back to the newest call received
  from it (calls.created_at).
- Status is computed live from last seen and office hours (agent_status()).
- Offline episodes are opened by the status check (status_check_service) and
  closed by note_seen() on the next sync, by the next check, or at the end of
  the office day. An episode lives within one office day, and its minutes are
  office minutes of that day only (episode_minutes()).

Takes a DB session and plain values, never FastAPI types.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app import models
from app.core import config, office_hours
from app.services import alert_service

ONLINE = "online"
OFFLINE = "offline"
OFF_HOURS = "off_hours"
NEVER_SYNCED = "never_synced"


def offline_after(settings: Optional[config.OfficeSettings] = None) -> timedelta:
    return timedelta(minutes=(settings or config.office_settings).offline_after_minutes)


@dataclass
class AgentStatus:
    status: str                       # online / offline / off_hours / never_synced
    offline_since: Optional[datetime]  # Offline only: last seen
    app_active: bool                  # seen less than OFFLINE_AFTER_MINUTES ago (any hour)


def agent_status(last_seen: Optional[datetime], now: datetime,
                 settings: Optional[config.OfficeSettings] = None) -> AgentStatus:
    """Never synced wins at any hour. Outside office hours it's Off hours (never
    a problem); inside, seen < OFFLINE_AFTER_MINUTES ago is Online, else Offline
    (exactly the threshold = Offline)."""
    if last_seen is None:
        return AgentStatus(NEVER_SYNCED, None, False)
    active = now - last_seen < offline_after(settings)
    if not office_hours.is_office_time(now, settings):
        return AgentStatus(OFF_HOURS, None, active)
    if active:
        return AgentStatus(ONLINE, None, True)
    return AgentStatus(OFFLINE, last_seen, False)


def active_phone_subquery(db: Session):
    """Per user with an active device: last_seen_at (heartbeat, else newest
    call received from it), recording_sources, app_version,
    contacts_permission and the device_status columns (manufacturer falls
    back to the brand sent at pairing). A replaced
    phone's heartbeats or calls never make the new one look alive."""
    Device, Call = models.Device, models.Call
    return (
        db.query(
            Device.user_id.label("user_id"),
            func.coalesce(func.max(Device.last_synced_at), func.max(Call.created_at)).label("last_seen_at"),
            Device.recording_sources.label("recording_sources"),
            Device.app_version.label("app_version"),
            Device.contacts_permission.label("contacts_permission"),
            Device.app_build.label("app_build"),
            Device.android_version.label("android_version"),
            Device.sdk_int.label("sdk_int"),
            func.coalesce(Device.manufacturer, Device.brand).label("manufacturer"),
            Device.model.label("model"),
            Device.permissions.label("permissions"),
            Device.device_status_at.label("device_status_at"),
        )
        .outerjoin(Call, Call.device_id == Device.id)
        .filter(Device.deactivated_at.is_(None))
        # One active device per user, so this adds no groups.
        .group_by(Device.user_id, Device.id)
        .subquery()
    )


@dataclass
class AgentSeen:
    id: str
    name: str
    created_at: Optional[datetime]
    last_seen_at: Optional[datetime]


def active_agents_last_seen(db: Session) -> list[AgentSeen]:
    """Every active agent with their last-seen time (None = never synced)."""
    phone = active_phone_subquery(db)
    rows = (
        db.query(models.User.id, models.User.name, models.User.created_at, phone.c.last_seen_at)
        .outerjoin(phone, phone.c.user_id == models.User.id)
        .filter(models.User.role == "agent", models.User.is_active.is_(True))
        .order_by(models.User.name)
        .all()
    )
    return [AgentSeen(r.id, r.name, r.created_at, r.last_seen_at) for r in rows]


# ---------- offline episodes ----------

def episode_day_window(episode: models.AgentOfflineEpisode) -> Optional[office_hours.Window]:
    """The office window of the day the episode was detected on."""
    return office_hours.office_window(office_hours.local_date(episode.detected_at))


def episode_minutes(episode: models.AgentOfflineEpisode, until: datetime) -> int:
    """Office minutes the episode counts up to `until` (its end if closed):
    only its own office day, from when the phone went quiet (or the day's
    start, for an agent still away from a previous day)."""
    window = episode_day_window(episode)
    if window is None:
        return 0
    end = min(until, episode.ended_at or until, window[1])
    return office_hours.office_minutes(max(episode.started_at, window[0]), end)


def close_episode(db: Session, episode: models.AgentOfflineEpisode, ended_at: datetime) -> None:
    """End an episode (never past its office day) and resolve its offline alerts."""
    window = episode_day_window(episode)
    if window is not None:
        ended_at = min(ended_at, window[1])
    episode.ended_at = max(ended_at, episode.started_at)
    episode.duration_minutes = episode_minutes(episode, episode.ended_at)
    db.flush()  # sessions don't autoflush: later queries must see it closed
    alert_service.resolve_alerts(db, episode.agent_id, alert_service.OFFLINE_TYPES, ended_at)


# Sync path: one round trip. Closes the agent's open episode (if any) and
# resolves an open never_synced alert; both hit partial unique indexes.
# Postgres runs a data-modifying CTE even when the outer query doesn't use it.
_NOTE_SEEN_SQL = text("""
WITH closed AS (
    UPDATE agent_offline_episodes SET ended_at = :at
    WHERE agent_id = :agent AND ended_at IS NULL
    RETURNING id
), first_sync AS (
    UPDATE alerts SET resolved_at = :at
    WHERE agent_id = :agent AND type = 'never_synced' AND resolved_at IS NULL
)
SELECT id FROM closed
""")


def note_seen(db: Session, agent_id: str, at: datetime) -> None:
    """The phone just contacted the server: end its offline episode now and
    resolve never_synced. Doesn't commit."""
    closed = db.execute(_NOTE_SEEN_SQL, {"agent": str(agent_id), "at": at}).scalars().all()
    for episode_id in closed:  # rare: only when coming back from an episode
        episode = db.get(models.AgentOfflineEpisode, episode_id)
        db.refresh(episode)
        close_episode(db, episode, at)


def _day_end(at: datetime) -> datetime:
    """End of the office day `at` falls on (`at` itself on a day off)."""
    window = office_hours.office_window(office_hours.local_date(at))
    return window[1] if window else at


def _finished_day_items(db: Session, now: datetime):
    """Open episodes and open frequent_offline alerts whose office day has
    ended by `now`, each with that day's end."""
    episodes = [
        (e, _day_end(e.detected_at))
        for e in db.query(models.AgentOfflineEpisode)
        .filter(models.AgentOfflineEpisode.ended_at.is_(None)).all()
    ]
    alerts = [
        (a, _day_end(a.created_at))
        for a in db.query(models.Alert)
        .filter(models.Alert.type == alert_service.FREQUENT_OFFLINE,
                models.Alert.resolved_at.is_(None)).all()
    ]
    return ([(e, end) for e, end in episodes if end <= now],
            [(a, end) for a, end in alerts if end <= now])


def end_of_day_pending(db: Session, now: datetime) -> bool:
    """Whether an end-of-day close is still due: something from an office day
    that has ended is still open. False once the close has run (idempotent)."""
    episodes, alerts = _finished_day_items(db, now)
    return bool(episodes or alerts)


def close_finished_days(db: Session, now: datetime) -> int:
    """End of office day: close every open episode whose office day has ended
    (at that day's end, so offline minutes never run overnight), and resolve
    frequent_offline alerts from finished days. Safe to run any time; also
    catches up after a missed end-of-day run. Returns episodes closed."""
    episodes, alerts = _finished_day_items(db, now)
    for episode, day_end in episodes:
        close_episode(db, episode, day_end)
    for alert, day_end in alerts:
        alert.resolved_at = day_end
    db.flush()
    return len(episodes)


# ---------- /admin/agents/{id}/status-history ----------

@dataclass
class StatusHistoryResult:
    episodes: list[models.AgentOfflineEpisode]
    checks: list[models.AgentStatusCheck]
    minutes: dict  # episode id -> office minutes (so far, for an open one)


def status_history(db: Session, agent_id: str, start: datetime, end: datetime,
                   now: datetime) -> StatusHistoryResult:
    """Offline episodes overlapping [start, end) and checks with slot_at in it, oldest first."""
    E, C = models.AgentOfflineEpisode, models.AgentStatusCheck
    episodes = (
        db.query(E)
        .filter(E.agent_id == str(agent_id), E.started_at < end,
                (E.ended_at.is_(None)) | (E.ended_at >= start))
        .order_by(E.detected_at).all()
    )
    checks = (
        db.query(C)
        .filter(C.agent_id == str(agent_id), C.slot_at >= start, C.slot_at < end)
        .order_by(C.slot_at).all()
    )
    minutes = {e.id: e.duration_minutes if e.ended_at is not None else episode_minutes(e, now)
               for e in episodes}
    return StatusHistoryResult(episodes, checks, minutes)
