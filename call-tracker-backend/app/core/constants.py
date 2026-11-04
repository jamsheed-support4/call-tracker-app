"""Values shared by more than one router."""
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import case, func


# Call types that never have a conversation, so never a recording. Some phones
# log ring time as the duration of a missed call; it must not count as talk time.
NO_RECORDING_DIRECTIONS = ("missed", "rejected", "blocked")
# Only these can be "answered" (and so expected to have a recording).
ANSWERED_DIRECTIONS = ("incoming", "outgoing")

# Stored recording_status values that mean "don't ask the phone for this
# recording": already stored, no talk time, or rejected as over the size limit.
# Used by /recordings/pending and by need_recording in /calls/batch.
RECORDING_NOT_WANTED_STATUSES = ("uploaded", "not_needed", "too_large")


def normalize_direction(direction: Optional[str]) -> str:
    """Call type as compared everywhere: trimmed, lower-case, '' for None."""
    return (direction or "").strip().lower()


def is_no_recording_direction(direction: Optional[str]) -> bool:
    return normalize_direction(direction) in NO_RECORDING_DIRECTIONS


def is_no_recording_direction_sql(column):
    """The same rule as is_no_recording_direction(), as a SQL condition."""
    return func.lower(func.trim(column)).in_(NO_RECORDING_DIRECTIONS)


def talk_seconds_sql(direction, duration):
    """A call's talk time, for every duration sum or average: 0 for missed,
    rejected and blocked calls (whatever they store is ring time), otherwise
    the stored duration (NULL as 0)."""
    return case((is_no_recording_direction_sql(direction), 0), else_=func.coalesce(duration, 0))


# What counts as a missed call, for every report (dashboard summary and the
# missed-call callback report): missed or rejected, any case.
MISSED_DIRECTIONS = ("missed", "rejected")


def is_missed(direction: Optional[str]) -> bool:
    return normalize_direction(direction) in MISSED_DIRECTIONS


def is_missed_sql(column):
    """The same rule as is_missed(), as a SQL condition on a direction column."""
    return func.lower(func.trim(column)).in_(MISSED_DIRECTIONS)


# Shortest password accepted anywhere passwords are set (admin change-password,
# agent create/edit).
MIN_PASSWORD_LENGTH = 8
# Longest password accepted where a usable admin password is set: bcrypt only
# uses the first 72 bytes, so anything after them would be silently ignored.
MAX_PASSWORD_BYTES = 72


# Dates without an explicit offset are taken as India time (IST has no DST).
IST = timezone(timedelta(hours=5, minutes=30))


def as_ist(value: datetime) -> datetime:
    """A naive datetime is India time; an aware one is left as it is."""
    return value.replace(tzinfo=IST) if value.tzinfo is None else value
