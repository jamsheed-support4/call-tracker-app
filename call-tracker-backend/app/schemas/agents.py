from typing import Optional

from pydantic import BaseModel, ConfigDict, field_validator


def _not_blank(value: str) -> str:
    # Blank or whitespace-only is a 422 like any other invalid field. The value
    # itself is kept as sent (not stripped).
    if not value.strip():
        raise ValueError("must not be blank")
    return value


class AgentIn(BaseModel):
    name: str
    email: str
    password: Optional[str] = None    # omitted = no password; agent pairs by connect code

    _name_email_not_blank = field_validator("name", "email")(_not_blank)


class AgentUpdate(BaseModel):
    name: str
    email: str
    password: Optional[str] = None    # blank/missing = keep current password
    is_active: Optional[bool] = None  # missing = keep current status

    _name_email_not_blank = field_validator("name", "email")(_not_blank)


class AgentOut(BaseModel):
    id: str
    name: str
    email: str
    role: str
    is_active: bool
    call_count: int = 0
    connect_code: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)
