"""Values shared by more than one router."""
from datetime import timedelta, timezone
from typing import Optional


# Call types that never have a conversation, so never a recording. Some phones
# log ring time as the duration of a missed call; it must not count as talk time.
NO_RECORDING_DIRECTIONS = ("missed", "rejected", "blocked")
# Only these can be "answered" (and so expected to have a recording).
ANSWERED_DIRECTIONS = ("incoming", "outgoing")


def is_no_recording_direction(direction: Optional[str]) -> bool:
    return (direction or "").strip().lower() in NO_RECORDING_DIRECTIONS


# Shortest password accepted anywhere passwords are set (admin change-password,
# agent create/edit).
MIN_PASSWORD_LENGTH = 8


# Dates without an explicit offset are taken as India time (IST has no DST).
IST = timezone(timedelta(hours=5, minutes=30))
