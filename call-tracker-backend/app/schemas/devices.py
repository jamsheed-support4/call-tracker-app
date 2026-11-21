import logging
from typing import Any, Literal, Optional

from pydantic import BaseModel, ValidationError, ValidatorFunctionWrapHandler, field_validator


class RecordingSources(BaseModel):
    """What the phone tracks and records, as the app reports it. Every field
    is optional: an app reports what it knows."""
    phone_calls: Optional[Literal["dialer", "cube"]] = None  # who records phone calls
    whatsapp_tracking: Optional[bool] = None    # WhatsApp calls are synced
    whatsapp_recording: Optional[bool] = None   # WhatsApp calls are recorded (Cube)
    notification_access: Optional[bool] = None  # the app may read notifications
    # The app suspects WhatsApp's own call notifications are off (it can't
    # see WhatsApp calls even with notification access).
    whatsapp_notifications_suspect: Optional[bool] = None

    def stored(self) -> dict:
        """As kept in devices.recording_sources (unreported fields left out)."""
        return self.model_dump(exclude_none=True)


def _lenient_sources(value: Any, handler: ValidatorFunctionWrapHandler) -> Optional[RecordingSources]:
    """recording_sources as sent, or None (= not reported: the stored value
    is kept) when it is invalid. Logged, never rejected: a bad report must not
    fail a heartbeat (the phone would look offline) or a pairing."""
    try:
        return handler(value)
    except ValidationError as e:
        logging.warning("Ignoring invalid recording_sources %r: %s", value, e.errors(include_url=False))
        return None


class DeviceIn(BaseModel):
    brand: Optional[str] = None
    model: Optional[str] = None
    android_version: Optional[str] = None
    tracked_sim_id: Optional[str] = None
    recording_sources: Optional[RecordingSources] = None  # invalid: ignored (see _lenient_sources)

    _sources_lenient = field_validator("recording_sources", mode="wrap")(_lenient_sources)

    def fields(self) -> dict:
        """Keyword arguments for device_service.register_device / connect_device."""
        data = self.model_dump(exclude={"recording_sources"})
        data["recording_sources"] = self.recording_sources.stored() if self.recording_sources else None
        return data


class ConnectIn(BaseModel):
    connect_code: str
    device: Optional[DeviceIn] = None


MAX_APP_VERSION_LENGTH = 32


def _lenient_app_version(value: Any) -> Optional[str]:
    """The app's versionName ("1.3.1"), trimmed, or None (= not reported: the
    stored value is kept) when missing or invalid. Logged, never rejected."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_APP_VERSION_LENGTH:
        logging.warning("Ignoring invalid app_version %r", value)
        return None
    return value.strip()


def _lenient_contacts_permission(value: Any) -> Optional[bool]:
    """contacts_permission as sent (a JSON true/false), or None (= not
    reported: the stored value is kept). Anything else is logged and ignored."""
    if value is None or isinstance(value, bool):
        return value
    logging.warning("Ignoring invalid contacts_permission %r", value)
    return None


class HeartbeatIn(BaseModel):
    """Optional body of /sync/heartbeat (old app versions send none). An
    invalid recording_sources, app_version or contacts_permission is logged and
    ignored, never a 422."""
    recording_sources: Optional[RecordingSources] = None
    app_version: Optional[str] = None  # the app's versionName, e.g. "1.3.1"
    # The app may read contacts (v1.3.3+); missing = not reported (unknown).
    contacts_permission: Optional[bool] = None

    _sources_lenient = field_validator("recording_sources", mode="wrap")(_lenient_sources)
    _version_lenient = field_validator("app_version", mode="before")(_lenient_app_version)
    _contacts_lenient = field_validator("contacts_permission", mode="before")(_lenient_contacts_permission)
