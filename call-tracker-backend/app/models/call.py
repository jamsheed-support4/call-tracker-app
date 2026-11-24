from sqlalchemy import (
    Boolean, CheckConstraint, Column, String, Integer, DateTime, ForeignKey, UniqueConstraint, Index,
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
    recording_status = Column(String, default="pending")  # pending/uploaded/not_found/not_needed/too_large/withheld
    created_at = Column(DateTime(timezone=True), default=utcnow)
    # phone_number in E.164 ("+919995817432"), for matching a lead's number
    # however it was written; NULL when it isn't a valid number. Set by
    # /calls/batch (call_service), backfilled by migration 0003.
    phone_normalized = Column(String)
    # 'phone' (the dialer's call log) or 'whatsapp'. Old app versions never
    # send it, so their calls are 'phone'.
    channel = Column(String, nullable=False, server_default="phone")
    # WhatsApp only: how the call record was created, 'notification' or 'cube'.
    source = Column(String)
    # WhatsApp only: the app's own id for the call (client_call_id is then
    # 'wa:' + client_key). NULL for phone calls.
    client_key = Column(String)
    # WhatsApp only: a group call (app v1.3.3+). NULL = not reported (older
    # app versions, and every phone call).
    is_group = Column(Boolean)
    # WhatsApp only: uploads whose audio couldn't be trimmed to the call
    # (recording_service). At MAX_TRIM_FAILURES the call is marked withheld.
    # NULL = none.
    recording_trim_failures = Column(Integer)

    device = relationship("Device", back_populates="calls")
    user = relationship("User", back_populates="calls")
    recording = relationship("Recording", back_populates="call", uselist=False)

    __table_args__ = (
        # The key rule: the same call from the same phone can never be stored twice.
        UniqueConstraint("device_id", "client_call_id", name="uq_device_call"),
        Index("ix_calls_user_started", "user_id", "started_at"),
        Index("ix_calls_started", "started_at"),
        Index("ix_calls_phone_normalized", "phone_normalized"),
        UniqueConstraint("device_id", "client_key", name="uq_device_client_key"),
        Index("ix_calls_channel", "channel"),
        CheckConstraint("channel IN ('phone', 'whatsapp')", name="ck_calls_channel"),
        CheckConstraint("source IS NULL OR source IN ('notification', 'cube')", name="ck_calls_source"),
    )
