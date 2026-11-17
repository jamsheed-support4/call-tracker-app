"""The 30-minute office-hours status check and the end-of-office-day close.

run_status_check() records the current slot (office_hours.current_slot) for
every active agent, opens / closes offline episodes and raises / resolves
alerts. run_end_of_day() closes episodes at the end of the office day and
applies retention. Both:

- take a Postgres transaction-level advisory lock first, so with several
  workers or instances (or the in-process scheduler plus an external cron)
  only one run does the work; the unique (agent_id, slot_at) is the second
  safety net;
- are idempotent: a slot already recorded for an agent is skipped for that
  agent, and a run outside office hours does nothing;
- never backfill: a missed run (deploy, restart) is just missing; the next
  one records its own slot.

Takes a DB session and plain values, never FastAPI types. Commits.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import models
from app.core import clock, config, office_hours
from app.models.utils import new_uuid
from app.services import agent_status_service as status_svc
from app.services import alert_service
from app.services.health_issues import format_duration, format_seen

# Arbitrary constant keys for pg_try_advisory_xact_lock ("dialync" status jobs).
STATUS_CHECK_LOCK = 0x4449_414C_0001
END_OF_DAY_LOCK = 0x4449_414C_0002

RAN = "ran"
OUTSIDE_OFFICE_HOURS = "outside_office_hours"
ALREADY_RECORDED = "already_recorded"
LOCKED = "locked"
END_OF_DAY_CLOSED = "end_of_day_closed"


@dataclass
class StatusCheckResult:
    # ran / outside_office_hours / already_recorded / locked / end_of_day_closed
    status: str
    slot_at: Optional[datetime] = None
    checked: int = 0                  # agents recorded for this slot by this run
    online: int = 0
    offline: int = 0
    never_synced: int = 0
    episodes_opened: int = 0
    episodes_closed: int = 0
    alerts_created: list[str] = field(default_factory=list)  # alert types
    checks_deleted: int = 0           # end_of_day_closed only: retention


@dataclass
class EndOfDayResult:
    status: str                       # ran / locked
    episodes_closed: int = 0
    checks_deleted: int = 0


def _try_lock(db: Session, key: int) -> bool:
    # Released automatically at commit / rollback, so it can never leak.
    return bool(db.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": key}).scalar())


def run_status_check(db: Session, now: Optional[datetime] = None) -> StatusCheckResult:
    now = now or clock.now()
    slot = office_hours.current_slot(now)
    if slot is None:
        return StatusCheckResult(OUTSIDE_OFFICE_HOURS)
    if not _try_lock(db, STATUS_CHECK_LOCK):
        db.rollback()
        return StatusCheckResult(LOCKED, slot_at=slot)

    result = StatusCheckResult(RAN, slot_at=slot)
    # A missed end-of-day run must not leave yesterday's episodes open.
    status_svc.close_finished_days(db, now)

    agents = status_svc.active_agents_last_seen(db)
    statuses = {a.id: status_svc.agent_status(a.last_seen_at, now) for a in agents}
    if agents:
        inserted = set(db.execute(
            insert(models.AgentStatusCheck)
            .values([
                dict(id=new_uuid(), agent_id=a.id, slot_at=slot, status=statuses[a.id].status,
                     last_seen_at=a.last_seen_at, created_at=now)
                for a in agents
            ])
            .on_conflict_do_nothing(constraint="uq_agent_status_checks_agent_slot")
            .returning(models.AgentStatusCheck.agent_id)
        ).scalars().all())
        if not inserted:
            db.commit()
            return StatusCheckResult(ALREADY_RECORDED, slot_at=slot)
        for agent in agents:
            if agent.id in inserted:
                _check_agent(db, agent, statuses[agent.id].status, now, result)
    db.commit()
    return result


def _open_episode(db: Session, agent_id: str) -> Optional[models.AgentOfflineEpisode]:
    return (db.query(models.AgentOfflineEpisode)
            .filter(models.AgentOfflineEpisode.agent_id == agent_id,
                    models.AgentOfflineEpisode.ended_at.is_(None))
            .one_or_none())


def _alert(db: Session, result: StatusCheckResult, **kw) -> None:
    if alert_service.create_alert(db, **kw) is not None:
        result.alerts_created.append(kw["type"])


def _check_agent(db: Session, agent: status_svc.AgentSeen, status: str, now: datetime,
                 result: StatusCheckResult) -> None:
    s = config.office_settings
    result.checked += 1
    episode = _open_episode(db, agent.id)

    if status == status_svc.NEVER_SYNCED:
        result.never_synced += 1
        created = agent.created_at or now
        if now - created >= timedelta(hours=s.alert_never_synced_hours):
            _alert(db, result, agent_id=agent.id, type=alert_service.NEVER_SYNCED, severity="high",
                   title=f"{agent.name} has never synced",
                   detail=f"Added {format_seen(created, now)}; the phone hasn't contacted the server yet.",
                   at=now)
        return

    alert_service.resolve_alerts(db, agent.id, [alert_service.NEVER_SYNCED], now)

    if status == status_svc.ONLINE:
        result.online += 1
        if episode is not None:
            # Back since the check that opened it: end at the contact that brought it back.
            status_svc.close_episode(db, episode, max(agent.last_seen_at, episode.started_at))
            result.episodes_closed += 1
        return

    # Offline.
    result.offline += 1
    if episode is None:
        episode = models.AgentOfflineEpisode(
            id=new_uuid(), agent_id=agent.id, started_at=agent.last_seen_at, detected_at=now)
        db.add(episode)
        db.flush()
        result.episodes_opened += 1
        _alert(db, result, agent_id=agent.id, type=alert_service.AGENT_OFFLINE, severity="medium",
               title=f"{agent.name} is offline",
               detail=f"Last seen {format_seen(agent.last_seen_at, now)}.",
               episode_id=episode.id, at=now)
        today = office_hours.office_window(office_hours.local_date(now))
        episodes_today = (
            db.query(func.count(models.AgentOfflineEpisode.id))
            .filter(models.AgentOfflineEpisode.agent_id == agent.id,
                    models.AgentOfflineEpisode.detected_at >= today[0])
            .scalar()
        )
        if episodes_today >= s.alert_frequent_offline_count:
            _alert(db, result, agent_id=agent.id, type=alert_service.FREQUENT_OFFLINE,
                   severity="medium",
                   title=f"{agent.name} went offline {episodes_today} times today",
                   detail="Often a sign of battery optimisation or a poor connection on the phone.",
                   at=now)

    minutes = status_svc.episode_minutes(episode, now)
    if minutes >= s.alert_long_offline_minutes:
        _alert(db, result, agent_id=agent.id, type=alert_service.AGENT_OFFLINE_LONG, severity="high",
               title=f"{agent.name} offline for {format_duration(timedelta(minutes=minutes))}",
               detail=f"Last seen {format_seen(agent.last_seen_at, now)} (office hours only).",
               episode_id=episode.id, at=now)


def run_job(db: Session, now: Optional[datetime] = None) -> StatusCheckResult:
    """What /internal/jobs/status-check does, so an external cron alone can
    drive everything: inside office hours, the status check; after office
    hours, the end-of-day close if it hasn't run yet for a finished office
    day (end_of_day_closed), else nothing (outside_office_hours). Every
    outcome is safe to repeat."""
    now = now or clock.now()
    if office_hours.current_slot(now) is not None:
        return run_status_check(db, now)
    if not status_svc.end_of_day_pending(db, now):
        db.rollback()  # end the read-only transaction
        return StatusCheckResult(OUTSIDE_OFFICE_HOURS)
    eod = run_end_of_day(db, now)
    if eod.status == LOCKED:  # the in-process end-of-day run has it
        return StatusCheckResult(LOCKED)
    return StatusCheckResult(END_OF_DAY_CLOSED, episodes_closed=eod.episodes_closed,
                             checks_deleted=eod.checks_deleted)


def run_end_of_day(db: Session, now: Optional[datetime] = None) -> EndOfDayResult:
    """Close the office day's open episodes at its end, resolve its
    frequent_offline alerts, and delete status checks past retention."""
    now = now or clock.now()
    if not _try_lock(db, END_OF_DAY_LOCK):
        db.rollback()
        return EndOfDayResult(LOCKED)
    closed = status_svc.close_finished_days(db, now)
    cutoff = now - timedelta(days=config.office_settings.status_check_retention_days)
    deleted = (db.query(models.AgentStatusCheck)
               .filter(models.AgentStatusCheck.slot_at < cutoff)
               .delete(synchronize_session=False))
    db.commit()
    return EndOfDayResult(RAN, episodes_closed=closed, checks_deleted=deleted)
