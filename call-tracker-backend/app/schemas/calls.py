import logging
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, computed_field, field_validator, model_validator

from app.core.constants import (
    CHANNEL_PHONE, CHANNEL_WHATSAPP, MAX_CONTACT_NAME_LENGTH,
    UNKNOWN_DIRECTION,
    call_outcome, normalize_direction, whatsapp_client_call_id,
)

Channel = Literal["phone", "whatsapp"]
WhatsAppSource = Literal["notification", "cube"]


# ---------- what the app sends us ----------

class CallIn(BaseModel):
    """One call in /calls/batch.

    Old app versions (v1.1.x) send phone calls without `channel`; those are
    taken exactly as before: channel 'phone', any direction, any or no number.

    With `channel` sent, the one extra rule is that direction 'unknown' is
    only allowed for WhatsApp. A WhatsApp call needs `client_key` (it has no
    call-log id); its client_call_id is always 'wa:' + client_key, whatever was
    sent. phone_number is optional for both channels (private numbers).
    """
    client_call_id: Optional[str] = None  # required for phone calls
    phone_number: Optional[str] = None
    contact_name: Optional[str] = None
    direction: str
    started_at: datetime
    duration_sec: int = 0
    channel: Optional[Channel] = None     # None (old app) = phone
    client_key: Optional[str] = None      # WhatsApp only: the app's id for the call
    source: Optional[WhatsAppSource] = None  # WhatsApp only: how the record was made
    # WhatsApp only: a group call (app v1.3.3+); None = not reported.
    is_group: Optional[bool] = None

    @field_validator("is_group", mode="before")
    @classmethod
    def _lenient_is_group(cls, v: Any) -> Optional[bool]:
        # A JSON true/false, or None. Anything else is logged and ignored:
        # a bad flag must not fail a sync.
        if v is None or isinstance(v, bool):
            return v
        logging.warning("Ignoring invalid is_group %r", v)
        return None

    @field_validator("contact_name")
    @classmethod
    def _cut_contact_name(cls, v: Optional[str]) -> Optional[str]:
        # Cut, never rejected: a long name must not fail a sync.
        return v[:MAX_CONTACT_NAME_LENGTH] if v is not None else None

    @model_validator(mode="after")
    def _channel_rules(self) -> "CallIn":
        channel_sent = self.channel is not None
        self.channel = self.channel or CHANNEL_PHONE
        if self.channel == CHANNEL_WHATSAPP:
            key = (self.client_key or "").strip()
            if not key:
                raise ValueError("client_key is required for WhatsApp calls")
            self.client_key = key
            self.client_call_id = whatsapp_client_call_id(key)
        else:
            if not self.client_call_id:
                raise ValueError("client_call_id is required for phone calls")
            # Only WhatsApp calls carry these.
            self.client_key = None
            self.source = None
            self.is_group = None
            if channel_sent and normalize_direction(self.direction) == UNKNOWN_DIRECTION:
                raise ValueError("direction 'unknown' is only allowed for WhatsApp calls")
        return self


class BatchIn(BaseModel):
    device_id: str
    user_id: str
    calls: list[CallIn]


# ---------- what we send back ----------

class CallOut(BaseModel):
    id: str
    phone_number: Optional[str]
    contact_name: Optional[str]
    direction: str
    started_at: Optional[datetime]
    duration_sec: int
    recording_status: str
    agent_name: Optional[str] = None
    channel: str = CHANNEL_PHONE            # phone / whatsapp
    source: Optional[str] = None            # WhatsApp: notification / cube
    is_group: Optional[bool] = None         # WhatsApp group call; null = not reported / phone
    # What the dashboard's Recording column shows (call_service.recording_state):
    # uploaded / pending / no_recording / not_found / too_large / withheld / none.
    recording_state: Optional[str] = None
    # Why there is no audio when the backend chose not to store it (withheld):
    # "No confirmed call" (Cube-only WhatsApp call) or "Couldn't trim
    # recording"; null otherwise (call_service.recording_reason).
    recording_reason: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

    @computed_field
    @property
    def outcome(self) -> str:
        """'unanswered' for an outgoing call with 0 s, otherwise the direction
        (trimmed, lower-case). Derived, never stored; direction is unchanged."""
        return call_outcome(self.direction, self.duration_sec)


class CallPage(BaseModel):
    items: list[CallOut]
    total: int  # all calls matching the filters, ignoring limit/offset
