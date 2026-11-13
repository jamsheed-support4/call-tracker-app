"""Values shared by more than one router."""
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import case, func


# Call types that never have a conversation, so never a recording. Some phones
# log ring time as the duration of a missed call; it must not count as talk time.
NO_RECORDING_DIRECTIONS = ("missed", "rejected", "blocked")
# Only these can be "answered", and only these are expected to have a recording
# (see needs_recording): every other type, known or not, is not_needed.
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


def needs_recording(direction: Optional[str]) -> bool:
    """Whether a call of this type can have a recording worth asking for: only
    incoming and outgoing. Missed, rejected, blocked, voicemail, other, and any
    unknown or empty direction never are (stored as not_needed, never listed
    in /recordings/pending or need_recording)."""
    return normalize_direction(direction) in ANSWERED_DIRECTIONS


def needs_recording_sql(column):
    """The same rule as needs_recording(), as a SQL condition (NULL is false)."""
    return func.coalesce(func.lower(func.trim(column)), "").in_(ANSWERED_DIRECTIONS)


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


# Call channels (calls.channel). Calls from old app versions are phone calls.
CHANNEL_PHONE = "phone"
CHANNEL_WHATSAPP = "whatsapp"
CHANNELS = (CHANNEL_PHONE, CHANNEL_WHATSAPP)
# A WhatsApp call's client_call_id is this + its client_key. Call-log ids are
# numbers, so the two can never collide on one device.
WHATSAPP_CLIENT_CALL_ID_PREFIX = "wa:"
def whatsapp_client_call_id(client_key: str) -> str:
    return WHATSAPP_CLIENT_CALL_ID_PREFIX + client_key


# Type of a WhatsApp call found only through its Cube recording. Not missed,
# its duration is talk time, and it never needs a recording (it came with one).
UNKNOWN_DIRECTION = "unknown"
# Longest contact_name stored; longer ones are cut.
MAX_CONTACT_NAME_LENGTH = 255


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
