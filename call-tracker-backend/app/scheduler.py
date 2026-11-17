"""In-process scheduler for the office-hours status check (started in the
FastAPI lifespan when STATUS_CHECK_ENABLED is true).

The run times come from office_hours.check_slots() for each weekday (not a
hard-coded cron), plus one end-of-day job at the end of each office day. Each
run takes a Postgres advisory lock (status_check_service), so several workers
or instances, or an external cron hitting /internal/jobs/status-check, never
double up. A run missed during a deploy or restart is skipped, not backfilled.
"""
import logging
from datetime import date, timedelta
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.core import config, office_hours
from app.db.session import SessionLocal
from app.services import status_check_service

# Under uvicorn's logger so INFO lines reach the console (and Render logs).
log = logging.getLogger("uvicorn.error.scheduler")

# A run that starts more than this late (e.g. a blocked loop) is dropped;
# the next slot runs normally.
MISFIRE_GRACE_SECONDS = 10 * 60
CRON_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")  # = date.weekday()


def _run_status_check() -> None:
    db = SessionLocal()
    try:
        result = status_check_service.run_status_check(db)
        log.info("Status check: %s (slot %s, %d agents, %d offline, alerts %s)", result.status,
                 result.slot_at, result.checked, result.offline, result.alerts_created or "none")
    except Exception:
        log.exception("Status check failed")
        db.rollback()
    finally:
        db.close()


def _run_end_of_day() -> None:
    db = SessionLocal()
    try:
        result = status_check_service.run_end_of_day(db)
        log.info("End of office day: %s (%d episodes closed, %d old checks deleted)",
                 result.status, result.episodes_closed, result.checks_deleted)
    except Exception:
        log.exception("End-of-day job failed")
        db.rollback()
    finally:
        db.close()


def _sample_day(weekday: int, today: Optional[date] = None) -> date:
    """The next date (from today) falling on that weekday: a representative day
    to read that weekday's slots from."""
    today = today or date.today()
    return today + timedelta(days=(weekday - today.weekday()) % 7)


def build_scheduler(today: Optional[date] = None) -> AsyncIOScheduler:
    """A scheduler with one cron job per weekday slot and one per office-day end."""
    tz = office_hours.tz()
    scheduler = AsyncIOScheduler(timezone=tz)
    defaults = dict(misfire_grace_time=MISFIRE_GRACE_SECONDS, coalesce=True, max_instances=1)
    for weekday, day_key in enumerate(CRON_DAYS):
        day = _sample_day(weekday, today)
        for slot in office_hours.check_slots(day):
            local = slot.astimezone(tz)
            scheduler.add_job(
                _run_status_check,
                CronTrigger(day_of_week=day_key, hour=local.hour, minute=local.minute, timezone=tz),
                id=f"status-check-{day_key}-{local:%H%M}", **defaults)
        window = office_hours.office_window(day)
        if window is not None:
            end = window[1].astimezone(tz)
            scheduler.add_job(
                _run_end_of_day,
                CronTrigger(day_of_week=day_key, hour=end.hour, minute=end.minute, timezone=tz),
                id=f"end-of-day-{day_key}", **defaults)
    return scheduler


def start() -> Optional[AsyncIOScheduler]:
    """Start the scheduler if STATUS_CHECK_ENABLED; returns it (None if off)."""
    if not config.office_settings.status_check_enabled:
        log.info("Status check scheduler is off (STATUS_CHECK_ENABLED=false)")
        return None
    scheduler = build_scheduler()
    scheduler.start()
    log.info("Status check scheduler started with %d jobs", len(scheduler.get_jobs()))
    return scheduler
