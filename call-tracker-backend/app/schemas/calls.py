from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict


# ---------- what the app sends us ----------

class CallIn(BaseModel):
    client_call_id: str
    phone_number: Optional[str] = None
    contact_name: Optional[str] = None
    direction: str
    started_at: datetime
    duration_sec: int = 0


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

    model_config = ConfigDict(from_attributes=True)


class CallPage(BaseModel):
    items: list[CallOut]
    total: int  # all calls matching the filters, ignoring limit/offset
