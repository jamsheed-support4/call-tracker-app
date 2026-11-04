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
