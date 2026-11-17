"""The one place "now" comes from, for office hours, agent status, the status
check and alerts. Always timezone-aware (UTC).

Tests freeze it (see the `frozen_clock` fixture in tests/conftest.py):

    clock.freeze(datetime(2026, 11, 16, 9, 45, tzinfo=IST))
    ...
    clock.unfreeze()
"""
from datetime import datetime, timezone
from typing import Optional

_frozen: Optional[datetime] = None


def now() -> datetime:
    if _frozen is not None:
        return _frozen
    return datetime.now(timezone.utc)


def freeze(at: datetime) -> None:
    global _frozen
    if at.tzinfo is None:
        raise ValueError("clock.freeze() needs a timezone-aware datetime")
    _frozen = at.astimezone(timezone.utc)


def unfreeze() -> None:
    global _frozen
    _frozen = None
