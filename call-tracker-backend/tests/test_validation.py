"""app.services.validation: the shared id check every service uses."""
import uuid

import pytest

from app.services.errors import ValidationFailed
from app.services.validation import canonical_uuid


def test_canonical_uuid_normalises():
    u = uuid.uuid4()
    assert canonical_uuid(str(u).upper(), "x") == str(u)
    assert canonical_uuid(u, "x") == str(u)


@pytest.mark.parametrize("bad", ["not-a-uuid", "", None, 42])
def test_canonical_uuid_rejects_malformed(bad):
    with pytest.raises(ValidationFailed) as e:
        canonical_uuid(bad, "device_id")
    assert e.value.message == "device_id must be a valid UUID"


def test_as_ist_reads_naive_times_as_india_time():
    from datetime import datetime, timedelta, timezone

    from app.core.constants import IST, as_ist
    assert as_ist(datetime(2026, 3, 10, 0, 0)) == datetime(2026, 3, 9, 18, 30, tzinfo=timezone.utc)
    aware = datetime(2026, 3, 10, tzinfo=timezone.utc)
    assert as_ist(aware) is aware
    assert as_ist(datetime(2026, 3, 10)).utcoffset() == timedelta(hours=5, minutes=30) == IST.utcoffset(None)
