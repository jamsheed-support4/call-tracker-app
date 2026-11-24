"""Values shared by more than one router."""
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, case, func, or_


# Call types that never have a conversation, so never a recording. Some phones
# log ring time as the duration of a missed call; it must not count as talk time.
NO_RECORDING_DIRECTIONS = ("missed", "rejected", "blocked")
# Only these can be "answered", and only these are expected to have a recording
# (see needs_recording): every other type, known or not, is not_needed.
ANSWERED_DIRECTIONS = ("incoming", "outgoing")

# Stored recording_status values that mean "don't ask the phone for this
# recording": already stored, no talk time, rejected as over the size limit, or
# withheld (a Cube-only WhatsApp call's audio, never stored: no confirmed call).
# Used by /recordings/pending and by need_recording in /calls/batch.
RECORDING_WITHHELD_STATUS = "withheld"
RECORDING_WITHHELD_REASON = "No confirmed call"
# Withheld after this many uploads of the same WhatsApp call couldn't be trimmed.
MAX_TRIM_FAILURES = 3
RECORDING_TRIM_FAILED_REASON = "Couldn't trim recording"


def recording_withheld_reason(recording_status: Optional[str], trim_failures: Optional[int]) -> Optional[str]:
    """Why a call's audio wasn't stored, for a withheld call; None otherwise."""
    if recording_status != RECORDING_WITHHELD_STATUS:
        return None
    if (trim_failures or 0) >= MAX_TRIM_FAILURES:
        return RECORDING_TRIM_FAILED_REASON
    return RECORDING_WITHHELD_REASON
RECORDING_NOT_WANTED_STATUSES = ("uploaded", "not_needed", "too_large", RECORDING_WITHHELD_STATUS)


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


# A call's outcome, derived (never stored): "unanswered" for an outgoing call
# with no talk time (the customer didn't pick up), otherwise its direction as
# compared everywhere (normalize_direction). Same rule on both channels. It is
# also what makes a missed-call callback "no answer" (missed_callbacks.py).
UNANSWERED_OUTCOME = "unanswered"
OUTCOMES = (UNANSWERED_OUTCOME,)  # the outcome values the call filters accept


def is_unanswered(direction: Optional[str], duration_sec: Optional[int]) -> bool:
    return normalize_direction(direction) == "outgoing" and (duration_sec or 0) <= 0


def is_unanswered_sql(direction, duration):
    """The same rule as is_unanswered(), as a SQL condition (NULL duration is 0)."""
    return and_(func.lower(func.trim(direction)) == "outgoing", func.coalesce(duration, 0) <= 0)


def call_outcome(direction: Optional[str], duration_sec: Optional[int]) -> str:
    return UNANSWERED_OUTCOME if is_unanswered(direction, duration_sec) else normalize_direction(direction)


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
# and its duration is talk time.
UNKNOWN_DIRECTION = "unknown"
WHATSAPP_SOURCE_CUBE = "cube"


def is_cube_only(channel: Optional[str], source: Optional[str], direction: Optional[str]) -> bool:
    """A WhatsApp call known only from its Cube recording (source 'cube',
    direction 'unknown')."""
    return (channel == CHANNEL_WHATSAPP and source == WHATSAPP_SOURCE_CUBE
            and normalize_direction(direction) == UNKNOWN_DIRECTION)


def is_cube_only_sql(channel, source, direction):
    """The same rule as is_cube_only(), as a SQL condition."""
    return and_(channel == CHANNEL_WHATSAPP, source == WHATSAPP_SOURCE_CUBE,
                func.lower(func.trim(direction)) == UNKNOWN_DIRECTION)


def wants_recording(direction: Optional[str], channel: Optional[str], source: Optional[str]) -> bool:
    """Whether a call with talk time has audio worth asking the phone for:
    incoming/outgoing (needs_recording), and Cube-only WhatsApp calls, whose
    audio is the Cube recording itself. Callers check duration > 0 themselves."""
    return needs_recording(direction) or is_cube_only(channel, source, direction)


def wants_recording_sql(call):
    """The same rule as wants_recording(), as a SQL condition on the calls
    table (pass models.Call)."""
    return or_(needs_recording_sql(call.direction),
               is_cube_only_sql(call.channel, call.source, call.direction))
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
