"""Office hours: the single source for "is it working time?".

Configured by OFFICE_HOURS / TIMEZONE (config.OfficeSettings), read at call
time so tests can swap the settings. A day's window is [start, end): 09:45 is
inside, 18:00 is not. Status checks run on 30-minute slots from the start of
the window while the slot is still inside it (Mon-Fri 09:45 ... 17:45 = 17
slots, Sat 09:45 ... 15:15 = 12, Sunday none).

Office hours never decide whether sync is accepted: that is 24/7. They only
decide the status label, offline counts and alerts.
"""
from datetime import date, datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from app.core import config

SLOT_MINUTES = 30
SLOT = timedelta(minutes=SLOT_MINUTES)

Window = tuple[datetime, datetime]


def _settings(settings: Optional[config.OfficeSettings]) -> config.OfficeSettings:
    return settings or config.office_settings


def tz(settings: Optional[config.OfficeSettings] = None) -> ZoneInfo:
    return _settings(settings).tz


def local_date(at: datetime, settings: Optional[config.OfficeSettings] = None) -> date:
    """The office-time-zone calendar date of an aware datetime."""
    return at.astimezone(tz(settings)).date()


def office_window(day: date, settings: Optional[config.OfficeSettings] = None) -> Optional[Window]:
    """(start, end) of that day's office hours as aware datetimes, or None on a day off."""
    s = _settings(settings)
    hours = s.hours[config.DAY_KEYS[day.weekday()]]
    if hours is None:
        return None
    zone = s.tz
    start, end = hours
    return datetime.combine(day, start, zone), datetime.combine(day, end, zone)


def is_office_time(at: datetime, settings: Optional[config.OfficeSettings] = None) -> bool:
    window = office_window(local_date(at, settings), settings)
    return window is not None and window[0] <= at < window[1]


def check_slots(day: date, settings: Optional[config.OfficeSettings] = None) -> list[datetime]:
    """The status-check slots of a day: every 30 min from the start while inside the window."""
    window = office_window(day, settings)
    if window is None:
        return []
    slots, slot = [], window[0]
    while slot < window[1]:
        slots.append(slot)
        slot += SLOT
    return slots


def current_slot(at: datetime, settings: Optional[config.OfficeSettings] = None) -> Optional[datetime]:
    """The latest slot at or before `at` on the same office day; None outside office hours."""
    if not is_office_time(at, settings):
        return None
    return max(s for s in check_slots(local_date(at, settings), settings) if s <= at)


def windows_between(since: datetime, until: datetime,
                    settings: Optional[config.OfficeSettings] = None) -> list[Window]:
    """Every office window on the dates from `since` to `until` (inclusive)."""
    day, last = local_date(since, settings), local_date(until, settings)
    windows = []
    while day <= last:
        w = office_window(day, settings)
        if w is not None:
            windows.append(w)
        day += timedelta(days=1)
    return windows


def office_minutes(start: datetime, end: datetime,
                   settings: Optional[config.OfficeSettings] = None) -> int:
    """Whole minutes of [start, end) that fall inside office hours (0 if end <= start)."""
    if end <= start:
        return 0
    seconds = 0.0
    for w_start, w_end in windows_between(start, end, settings):
        overlap = min(end, w_end) - max(start, w_start)
        if overlap > timedelta(0):
            seconds += overlap.total_seconds()
    return int(seconds // 60)
