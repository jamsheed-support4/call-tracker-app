"""Input checks shared by the services. Failures are app.services.errors
exceptions, so routes map them to HTTP like any other service error."""
import uuid
from typing import Union

from app.services.errors import ValidationFailed


def canonical_uuid(value: Union[str, uuid.UUID], name: str) -> str:
    """Canonical form of an id; a malformed one is ValidationFailed (the API's 422),
    so it never reaches the database as an unhandled error."""
    try:
        return str(value if isinstance(value, uuid.UUID) else uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise ValidationFailed(f"{name} must be a valid UUID") from None
