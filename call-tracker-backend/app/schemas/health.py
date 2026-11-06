from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class AgentHealth(BaseModel):
    user_id: str
    name: str
    answered_calls: int  # calls in the window that should have a recording
    recordings: int  # of those, uploaded
    missing: int  # answered_calls - recordings
    uploading: int  # pending calls received within the grace period (not counted as missing)
    coverage: Optional[float]  # recordings ÷ answered_calls (0..1); None if no answered calls
    recording_badge: str  # good / low / none / no_calls
    last_synced_at: Optional[datetime]  # device heartbeat, else newest call received (IST)
    last_call_at: Optional[datetime]  # newest call start time (IST)
    sync_badge: str  # active / stale / critical / no_data


class HealthReport(BaseModel):
    days: int
    generated_at: datetime  # IST
    agents: list[AgentHealth]
