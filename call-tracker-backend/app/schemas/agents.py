
from typing import Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from app.core.employee_code import normalize_employee_code


def _not_blank(value: str) -> str:
    # Blank or whitespace-only values are rejected.
    # The original value is preserved.
    if not value.strip():
        raise ValueError("must not be blank")
    return value


class AgentIn(BaseModel):
    name: str
    email: str
    password: Optional[str] = None
    employee_code: Optional[str] = None

    _name_email_not_blank = field_validator("name", "email")(_not_blank)
    _employee_code_normalized = field_validator(
        "employee_code"
    )(normalize_employee_code)


class AgentUpdate(BaseModel):
    name: str
    email: str
    password: Optional[str] = None
    employee_code: Optional[str] = None
    is_active: Optional[bool] = None

    _name_email_not_blank = field_validator("name", "email")(_not_blank)
    _employee_code_normalized = field_validator(
        "employee_code"
    )(normalize_employee_code)


class AgentOut(BaseModel):
    id: str
    name: str
    email: str
    role: str
    is_active: bool
    call_count: int = 0
    connect_code: Optional[str] = None

    # Public name employee_code; the value lives in users.workpulse_employee_id.
    # Read from an ORM row or a dict with either name; always serialized as
    # employee_code (no serialization alias), so the column name never leaks.
    employee_code: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("employee_code", "workpulse_employee_id"),
    )

    model_config = ConfigDict(from_attributes=True)
