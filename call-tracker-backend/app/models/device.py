from sqlalchemy import Column, String, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.session import Base
from app.models.utils import new_uuid, utcnow


# One phone belonging to one employee.
class Device(Base):
    __tablename__ = "devices"

    id = Column(UUID(as_uuid=False), primary_key=True, default=new_uuid)
    user_id = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=False)
    brand = Column(String)              # 'samsung', 'xiaomi' ...
    model = Column(String)
    android_version = Column(String)
    app_version = Column(String)
    tracked_sim_id = Column(String)     # company SIM to track
    recording_folder = Column(String)
    last_synced_at = Column(DateTime(timezone=True))
    # Rotated on every successful pairing via POST /devices/connect. A device row
    # is reused across pairings (one per user), so this value — not the row id —
    # is what makes an older device-bound token stop validating.
    session_token = Column(String)
    registered_at = Column(DateTime(timezone=True), default=utcnow)

    user = relationship("User", back_populates="devices")
    calls = relationship("Call", back_populates="device")

    __table_args__ = (
        # One device per user (see device_service.upsert_device).
        UniqueConstraint("user_id", name="uq_devices_user_id"),
    )
