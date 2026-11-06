"""All ORM models. Importing this package registers every table on Base."""
from app.models.user import User
from app.models.device import Device
from app.models.call import Call
from app.models.recording import Recording

__all__ = ["User", "Device", "Call", "Recording"]
