from typing import Optional

from pydantic import BaseModel, ConfigDict


class AgentIn(BaseModel):
    name: str
    email: str
    password: Optional[str] = None    # omitted = no password; agent pairs by connect code


class AgentUpdate(BaseModel):
    name: str
    email: str
    password: Optional[str] = None    # blank/missing = keep current password
    is_active: Optional[bool] = None  # missing = keep current status


class AgentOut(BaseModel):
    id: str
    name: str
    email: str
    role: str
    is_active: bool
    call_count: int = 0
    connect_code: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)
