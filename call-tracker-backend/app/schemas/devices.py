from typing import Optional

from pydantic import BaseModel


class DeviceIn(BaseModel):
    brand: Optional[str] = None
    model: Optional[str] = None
    android_version: Optional[str] = None
    tracked_sim_id: Optional[str] = None


class ConnectIn(BaseModel):
    connect_code: str
    device: Optional[DeviceIn] = None
