"""Exceptions the services raise. Routes turn them into HTTP responses.

Services never import FastAPI, so they report failures with these instead of
HTTPException. Each carries the user-facing message; the route decides the
status code.
"""


class ServiceError(Exception):
    """Base class. `message` is the text the API returns as `detail`."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotFound(ServiceError):
    """The thing asked for doesn't exist (or isn't visible to this caller)."""


class ValidationFailed(ServiceError):
    """The input is well-formed but breaks a rule (e.g. password too short)."""


class WrongPassword(ValidationFailed):
    """A password the caller had to prove they know was wrong (e.g. the current
    password on change-password). Routes may throttle these."""


class Forbidden(ServiceError):
    """The thing exists but belongs to someone else (e.g. another agent's device)."""


class Conflict(ServiceError):
    """The request clashes with existing data (e.g. email taken, agent has calls)."""


class Unauthorized(ServiceError):
    """The caller's credential is not accepted (e.g. bad connect code, stale device token)."""


class Unavailable(ServiceError):
    """Something the service depends on (e.g. recording storage) failed; worth retrying."""


class TooLarge(ServiceError):
    """An upload is over the size limit (e.g. a recording over MAX_UPLOAD_BYTES)."""
