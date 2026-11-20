from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID

from app.db.session import Base
from app.models.utils import new_uuid, utcnow


# A WhatsApp client_key that no longer has a call of its own: a Cube-only
# fallback call merged into the notification call of the same real call (see
# services/whatsapp_merge.py). The phone that made the fallback still knows the
# call only by this key, so /calls/batch and /recordings/upload resolve it to
# call_id: a resend is skipped, and the recording uploaded under it lands on
# the kept call.
class CallKeyAlias(Base):
    __tablename__ = "call_key_aliases"

    id = Column(UUID(as_uuid=False), primary_key=True, default=new_uuid)
    device_id = Column(UUID(as_uuid=False), ForeignKey("devices.id"), nullable=False)
    client_key = Column(String, nullable=False)
    # The call this key now means (the notification call).
    call_id = Column(UUID(as_uuid=False), ForeignKey("calls.id", ondelete="CASCADE"), nullable=False)
    merged_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    # The merged-away Cube call, kept for the record.
    merged_started_at = Column(DateTime(timezone=True))
    merged_duration_sec = Column(Integer)
    merged_contact_name = Column(String)

    __table_args__ = (
        UniqueConstraint("device_id", "client_key", name="uq_call_key_aliases_device_key"),
        Index("ix_call_key_aliases_call_id", "call_id"),
    )
