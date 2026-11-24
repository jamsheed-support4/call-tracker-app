from sqlalchemy import Column, String, DateTime, ForeignKey, BigInteger, Integer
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
    # WhatsApp recordings only (trimmed to the call, audio_trim): the length
    # of the file as the phone uploaded it, and of the stored file, in whole
    # seconds. NULL = not measured (phone recordings, rows from before 0009,
    # or an upload whose length couldn't be read).
    source_duration_sec = Column(Integer)
    stored_duration_sec = Column(Integer)

    call = relationship("Call", back_populates="recording")
