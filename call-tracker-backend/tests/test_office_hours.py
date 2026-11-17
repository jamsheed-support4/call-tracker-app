"""app.core.office_hours and the office-hours settings: boundaries with a
frozen clock, slots per day, overrides and startup validation."""
from datetime import date, datetime, time, timedelta

import pytest
from pydantic import ValidationError

from app.core import clock, config, office_hours
from app.core.constants import IST

MON, SAT, SUN = date(2026, 11, 16), date(2026, 11, 21), date(2026, 11, 22)


def at(day, h, m=0):
    return datetime.combine(day, time(h, m), IST)


@pytest.mark.parametrize("when,inside", [
    (at(MON, 9, 44), False),
    (at(MON, 9, 45), True),
    (at(MON, 17, 59), True),
    (at(MON, 18, 0), False),
    (at(SAT, 9, 45), True),
    (at(SAT, 15, 29), True),
    (at(SAT, 15, 30), False),
    (at(SUN, 0, 0), False),
    (at(SUN, 12, 0), False),
    (at(SUN, 23, 59), False),
])
def test_is_office_time_with_frozen_clock(frozen_clock, when, inside):
    frozen_clock(when)
    assert office_hours.is_office_time(clock.now()) is inside


def test_frozen_clock_is_utc_and_aware(frozen_clock):
    frozen_clock(at(MON, 9, 45))
    now = clock.now()
    assert now.utcoffset() == timedelta(0) and now == at(MON, 9, 45)


def test_frozen_clock_rejects_naive():
    with pytest.raises(ValueError):
        clock.freeze(datetime(2026, 11, 16, 9, 45))


def test_utc_instant_uses_office_time_zone():
    # 04:15 UTC = 09:45 IST on Monday.
    from datetime import timezone
    assert office_hours.is_office_time(datetime(2026, 11, 16, 4, 15, tzinfo=timezone.utc))
    assert not office_hours.is_office_time(datetime(2026, 11, 16, 4, 14, tzinfo=timezone.utc))


def test_office_window():
    assert office_hours.office_window(MON) == (at(MON, 9, 45), at(MON, 18, 0))
    assert office_hours.office_window(SAT) == (at(SAT, 9, 45), at(SAT, 15, 30))
    assert office_hours.office_window(SUN) is None


@pytest.mark.parametrize("day,count,first,last", [
    (MON, 17, (9, 45), (17, 45)),
    (date(2026, 11, 20), 17, (9, 45), (17, 45)),  # Friday
    (SAT, 12, (9, 45), (15, 15)),
    (SUN, 0, None, None),
])
def test_check_slots(day, count, first, last):
    slots = office_hours.check_slots(day)
    assert len(slots) == count
    if count:
        assert slots[0] == at(day, *first) and slots[-1] == at(day, *last)
        assert all(b - a == timedelta(minutes=30) for a, b in zip(slots, slots[1:]))


@pytest.mark.parametrize("when,slot", [
    (at(MON, 9, 45), at(MON, 9, 45)),
    (at(MON, 10, 14), at(MON, 9, 45)),
    (at(MON, 10, 15), at(MON, 10, 15)),
    (at(MON, 17, 59), at(MON, 17, 45)),
    (at(MON, 18, 0), None),
    (at(MON, 9, 44), None),
    (at(SAT, 15, 29), at(SAT, 15, 15)),
    (at(SUN, 11, 0), None),
])
def test_current_slot(when, slot):
    assert office_hours.current_slot(when) == slot


def test_office_minutes_skip_nights_and_sunday():
    assert office_hours.office_minutes(at(MON, 9, 0), at(MON, 10, 0)) == 15
    assert office_hours.office_minutes(at(MON, 17, 0), at(MON + timedelta(days=1), 10, 0)) == 60 + 15
    # Saturday 15:00 -> Monday 10:00: 30 min Saturday, nothing Sunday, 15 min Monday.
    assert office_hours.office_minutes(at(SAT, 15, 0), at(SUN + timedelta(days=1), 10, 0)) == 45
    assert office_hours.office_minutes(at(SUN, 8, 0), at(SUN, 20, 0)) == 0
    assert office_hours.office_minutes(at(MON, 12, 0), at(MON, 11, 0)) == 0


# ---------- settings ----------

def test_settings_overrides(office_settings):
    office_settings(office_hours=(
        '{"mon":"09:00-17:00","tue":"09:00-17:00","wed":"09:00-17:00","thu":"09:00-17:00",'
        '"fri":"09:00-17:00","sat":"10:00-13:00","sun":"10:00-11:00"}'))
    assert office_hours.office_window(SAT) == (at(SAT, 10), at(SAT, 13))
    assert len(office_hours.check_slots(SAT)) == 6
    assert len(office_hours.check_slots(SUN)) == 2
    assert office_hours.is_office_time(at(MON, 9, 0)) and not office_hours.is_office_time(at(MON, 17, 0))


def test_timezone_override(office_settings):
    office_settings(timezone="Asia/Dubai")  # UTC+4: 09:45 Dubai = 11:15 IST
    assert not office_hours.is_office_time(at(MON, 10, 0))
    assert office_hours.is_office_time(at(MON, 11, 15))


def test_defaults():
    s = config.OfficeSettings()
    assert (s.offline_after_minutes, s.timezone, s.alert_long_offline_minutes,
            s.alert_frequent_offline_count) == (30, "Asia/Kolkata", 120, 3)
    assert s.hours["sun"] is None and s.hours["sat"] == (time(9, 45), time(15, 30))


@pytest.mark.parametrize("raw", [
    "not json",
    "[]",
    '{"mon":"09:45-18:00"}',  # days missing
    '{"mon":"09:45-18:00","tue":null,"wed":null,"thu":null,"fri":null,"sat":null,"sun":null,"xyz":null}',
    '{"mon":"18:00-09:45","tue":null,"wed":null,"thu":null,"fri":null,"sat":null,"sun":null}',
    '{"mon":"9:45-18:00","tue":null,"wed":null,"thu":null,"fri":null,"sat":null,"sun":null}',
    '{"mon":"09:45-24:00","tue":null,"wed":null,"thu":null,"fri":null,"sat":null,"sun":null}',
    '{"mon":"09:45","tue":null,"wed":null,"thu":null,"fri":null,"sat":null,"sun":null}',
    '{"mon":945,"tue":null,"wed":null,"thu":null,"fri":null,"sat":null,"sun":null}',
])
def test_invalid_office_hours_fail_at_startup(raw):
    with pytest.raises(ValidationError, match="OFFICE_HOURS|HH:MM"):
        config.OfficeSettings(office_hours=raw)


def test_invalid_timezone_and_threshold_fail_at_startup():
    with pytest.raises(ValidationError, match="TIMEZONE"):
        config.OfficeSettings(timezone="Mars/Olympus")
    with pytest.raises(ValidationError):
        config.OfficeSettings(offline_after_minutes=0)
    with pytest.raises(ValidationError, match="LATEST_APP_VERSION"):
        config.OfficeSettings(latest_app_version="latest")


def test_env_vars_are_read(monkeypatch):
    monkeypatch.setenv("OFFLINE_AFTER_MINUTES", "15")
    monkeypatch.setenv("LATEST_APP_VERSION", " 1.4.0 ")
    s = config.OfficeSettings()
    assert (s.offline_after_minutes, s.latest_app_version) == (15, "1.4.0")


@pytest.mark.parametrize("v,parsed", [
    ("1.3.1", (1, 3, 1)), ("1.4", (1, 4)), (" 2 ", (2,)), ("1.3-beta", None), ("seed", None),
    ("", None), (None, None),
])
def test_parse_version(v, parsed):
    assert config.parse_version(v) == parsed
