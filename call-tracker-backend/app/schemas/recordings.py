from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict


class PendingRecordingOut(BaseModel):
    client_call_id: str
    phone_number: Optional[str]
    contact_name: Optional[str]
    started_at: Optional[datetime]
    duration_sec: int

    model_config = ConfigDict(from_attributes=True)
