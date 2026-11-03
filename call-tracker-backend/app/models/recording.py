from sqlalchemy import Column, String, DateTime, ForeignKey, BigInteger
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.session import Base
from app.models.utils import new_uuid, utcnow


# The audio file for a call — we store only a LINK, never the audio itself.
class Recording(Base):
    __tablename__ = "recordings"

    id = Column(UUID(as_uuid=False), primary_key=True, default=new_uuid)
    call_id = Column(UUID(as_uuid=False), ForeignKey("calls.id"), unique=True, nullable=False)
    storage_key = Column(String)        # path/key in S3 or file server
    size_bytes = Column(BigInteger)
    mime_type = Column(String)
    uploaded_at = Column(DateTime(timezone=True), default=utcnow)

    call = relationship("Call", back_populates="recording")
