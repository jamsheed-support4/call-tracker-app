from sqlalchemy import (
    Column, String, Integer, DateTime, ForeignKey, UniqueConstraint, Index,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.session import Base
from app.models.utils import new_uuid, utcnow


# One call from the phone's call log.
class Call(Base):
    __tablename__ = "calls"

    id = Column(UUID(as_uuid=False), primary_key=True, default=new_uuid)
    device_id = Column(UUID(as_uuid=False), ForeignKey("devices.id"), nullable=False)
    user_id = Column(UUID(as_uuid=False), ForeignKey("users.id"), nullable=False)
    client_call_id = Column(String, nullable=False)   # CallLog._ID from the phone
    phone_number = Column(String)
    contact_name = Column(String)
    direction = Column(String)          # incoming / outgoing / missed / rejected
    started_at = Column(DateTime(timezone=True))
    duration_sec = Column(Integer, default=0)
    recording_status = Column(String, default="pending")  # pending/uploaded/not_found/not_needed/too_large
    created_at = Column(DateTime(timezone=True), default=utcnow)

    device = relationship("Device", back_populates="calls")
    user = relationship("User", back_populates="calls")
    recording = relationship("Recording", back_populates="call", uselist=False)

    __table_args__ = (
        # The key rule: the same call from the same phone can never be stored twice.
        UniqueConstraint("device_id", "client_call_id", name="uq_device_call"),
        Index("ix_calls_user_started", "user_id", "started_at"),
        Index("ix_calls_started", "started_at"),
    )
