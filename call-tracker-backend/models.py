import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column, String, Integer, Boolean, DateTime, ForeignKey, BigInteger,
    UniqueConstraint, Index,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from database import Base


def new_uuid() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# Employees and admins who use the system.
class User(Base):
    __tablename__ = "users"

    id = Column(UUID(as_uuid=False), primary_key=True, default=new_uuid)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False)
    # Nullable: agents created for connect-code onboarding have no password.
    # Admins always have one.
    password_hash = Column(String)
    role = Column(String, nullable=False, default="agent")  # 'admin' or 'agent'
    # Short pairing code an agent types on their phone (see connect_code.py).
    # Admins leave it NULL; every agent has one.
    connect_code = Column(String, unique=True)
    is_active = Column(Boolean, nullable=False, default=True)
    # The phone this agent is currently paired to. Agent tokens are bound to it,
    # so pairing a new phone cuts off the old one ("newest device wins").
    # Deliberately no ForeignKey: users and devices would reference each other,
    # and deleting an agent's device rows must not trip a constraint here.
    current_device_id = Column(UUID(as_uuid=False))
    created_at = Column(DateTime(timezone=True), default=utcnow)

    devices = relationship("Device", back_populates="user")
    calls = relationship("Call", back_populates="user")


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
    recording_status = Column(String, default="pending")  # pending/uploaded/not_found/not_needed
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