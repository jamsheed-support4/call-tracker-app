from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from app.schemas.devices import RecordingSources


class AgentHealth(BaseModel):
    user_id: str
    name: str
    # Recording coverage of phone calls (WhatsApp calls: the whatsapp_* fields).
    answered_calls: int  # calls in the window that should have a recording
    recordings: int  # of those, uploaded
    missing: int  # answered_calls - recordings
    uploading: int  # pending calls received within the grace period (not counted as missing)
    coverage: Optional[float]  # recordings ÷ answered_calls (0..1); None if no answered calls
    recording_badge: str  # good / low / none / no_calls
    last_synced_at: Optional[datetime]  # device heartbeat, else newest call received (IST)
    last_call_at: Optional[datetime]  # newest call start time (IST), either channel
    sync_badge: str  # active / stale / critical / no_data
    whatsapp_answered_calls: int
    whatsapp_recordings: int
    whatsapp_missing: int
    whatsapp_uploading: int
    whatsapp_coverage: Optional[float]
    whatsapp_recording_badge: str  # good / low / none / no_calls
    recording_sources: Optional[RecordingSources]  # last heartbeat report; null if never


class HealthReport(BaseModel):
    days: int
    generated_at: datetime  # IST
    agents: list[AgentHealth]
