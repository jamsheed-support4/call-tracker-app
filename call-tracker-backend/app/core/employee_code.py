"""Company employee codes (users.workpulse_employee_id; API field employee_code).

The one definition of a valid code. The API schemas turn its ValueError into a
422; agent_service turns it into ValidationFailed for callers that skip the
schemas. The database adds ck_users_workpulse_employee_id_upper on top.
"""
import re
from typing import Optional

MAX_LENGTH = 32
_ALLOWED = re.compile(r"[A-Za-z0-9._-]+")

BLANK = "Employee code must not be blank"
TOO_LONG = f"Employee code must not exceed {MAX_LENGTH} characters"
BAD_CHARACTERS = "Employee code may only contain letters, numbers, dots, underscores and hyphens"


def normalize_employee_code(value: Optional[str]) -> Optional[str]:
    """Trim and uppercase a code. None stays None (a standalone agent).

    Raises ValueError (with a message fit to show the admin) for a blank code,
    one over MAX_LENGTH characters, or one with anything other than letters,
    digits, dots, underscores and hyphens.
    """
    if value is None:
        return None
    value = value.strip()
    if not value:
        raise ValueError(BLANK)
    if len(value) > MAX_LENGTH:
        raise ValueError(TOO_LONG)
    if not _ALLOWED.fullmatch(value):
        raise ValueError(BAD_CHARACTERS)
    return value.upper()
