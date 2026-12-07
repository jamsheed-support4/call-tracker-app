"""Response shapes of the read-only CRM integration API (/integrations/*)."""
from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from app import models
from app.core.constants import IST, call_outcome, normalize_direction
from app.services.integration_service import IntegrationCall


class IntegrationAgentOut(BaseModel):
    id: str
    name: str
    phone: Optional[str] = None  # agents have no phone number stored yet: always null
    email: Optional[str] = None
    is_active: bool
    employee_code: Optional[str] = None    # users.workpulse_employee_id, upper case; null = none
    created_at: Optional[datetime] = None  # ISO 8601 with offset, India time (+05:30)

    @classmethod
    def from_user(cls, user: models.User) -> "IntegrationAgentOut":
        return cls(
            id=user.id, name=user.name, phone=None, email=user.email, is_active=user.is_active,
            employee_code=user.workpulse_employee_id,
            created_at=user.created_at.astimezone(IST) if user.created_at else None,
        )


class IntegrationCallAgent(BaseModel):
    id: str
    name: str
    phone: Optional[str] = None  # always null for now (see IntegrationAgentOut)


class IntegrationCallOut(BaseModel):
    id: str
    agent: IntegrationCallAgent
    phone: Optional[str]          # E.164; null when the number isn't valid
    phone_raw: Optional[str]      # as the phone's call log had it
    type: str                     # incoming / outgoing / missed / rejected / unknown (or what the phone sent)
    outcome: str                  # 'unanswered' for outgoing with 0 s, otherwise the same as type
    started_at: Optional[datetime]  # ISO 8601 with offset, India time (+05:30)
    duration_sec: int
    has_recording: bool
    channel: str                  # phone / whatsapp
    contact_name: Optional[str]   # as the phone had it saved; null if not a saved contact
    is_group: Optional[bool] = None  # WhatsApp group call; null = not reported (older apps, phone calls)

    @classmethod
    def from_call(cls, found: IntegrationCall) -> "IntegrationCallOut":
        c = found.call
        return cls(
            id=c.id,
            agent=IntegrationCallAgent(id=c.user.id, name=c.user.name, phone=None),
            phone=c.phone_normalized,
            phone_raw=c.phone_number,
            type=normalize_direction(c.direction),
            outcome=call_outcome(c.direction, c.duration_sec),
            started_at=c.started_at.astimezone(IST) if c.started_at else None,
            duration_sec=c.duration_sec or 0,
            has_recording=found.has_recording,
            channel=c.channel,
            contact_name=c.contact_name,
            is_group=c.is_group,
        )


class IntegrationCallPage(BaseModel):
    items: list[IntegrationCallOut]
    total: int      # all matching calls, ignoring paging
    page: int
    page_size: int


class RecordingUrlOut(BaseModel):
    url: str
    expires_in: int     # seconds
    content_type: str   # audio/mp4 for converted recordings
