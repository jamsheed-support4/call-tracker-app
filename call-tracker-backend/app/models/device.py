from sqlalchemy import Boolean, Column, String, DateTime, ForeignKey, Index, Integer, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.db.session import Base
from app.models.utils import new_uuid, utcnow


# One phone pairing of one employee. Every /devices/connect creates a new row
# and deactivates the previous one, so a replaced or reset phone never shares a
# row (and so never shares client_call_ids) with the phone before it. Old rows
# stay: their calls keep pointing at them.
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
    # Set when the row is created by POST /devices/connect; device-bound tokens
    # carry it, and it must still match for them to validate.
    session_token = Column(String)
    registered_at = Column(DateTime(timezone=True), default=utcnow)
    # When a newer pairing replaced this phone. NULL = the user's active device.
    deactivated_at = Column(DateTime(timezone=True))
    # What the phone last reported in /sync/heartbeat: {phone_calls:
    # "dialer"|"cube", whatsapp_tracking, whatsapp_recording,
    # notification_access, whatsapp_notifications_suspect}. NULL until it
    # reports (old app versions never do).
    recording_sources = Column(JSONB)
    # Whether the app may read contacts (v1.3.3+ heartbeat). NULL = never
    # reported (older app versions): unknown.
    contacts_permission = Column(Boolean)
    # The phone's last device_status report in /sync/heartbeat (app v1.3.3+).
    # app_version, android_version and model above are filled from it too
    # (android_version / model / brand are also set at pairing). NULL = never
    # reported (older app versions).
    app_build = Column(Integer)         # the app's versionCode
    sdk_int = Column(Integer)           # Build.VERSION.SDK_INT, e.g. 34
    manufacturer = Column(String)       # Build.MANUFACTURER (brand is Build.BRAND, from pairing)
    # {"<key>": true/false}; keys are defined by the app (call_log, contacts,
    # all_files_access, battery_unrestricted, notification_listener, cube_installed).
    permissions = Column(JSONB)
    device_status_at = Column(DateTime(timezone=True))  # when device_status was last reported

    user = relationship("User", back_populates="devices")
    calls = relationship("Call", back_populates="device")

    __table_args__ = (
        # At most one active device per user (see device_service).
        Index("uq_devices_user_active", "user_id", unique=True,
              postgresql_where=text("deactivated_at IS NULL")),
    )
