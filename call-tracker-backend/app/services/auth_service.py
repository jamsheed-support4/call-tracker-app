"""Auth: admin password login, changing an admin's own password, and the user
checks behind every authenticated request.

Takes a DB session and plain values, never FastAPI types. Failures are raised
as app.services.errors exceptions; the routes (and get_current_user) map them
to HTTP. Rate limiting is not done here: it depends on the request IP, so it
stays in the /auth/login route. Password hashing and JWTs live in
app.core.security; device binding lives in device_service.
"""
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app import models
from app.core.constants import MAX_PASSWORD_BYTES, MIN_PASSWORD_LENGTH
from app.core.security import (
    TOKEN_EXPIRE_HOURS, create_token, dummy_verify_password, hash_password, verify_password,
)
from app.services.errors import Unauthorized, ValidationFailed, WrongPassword
from app.services.user_email import normalize_email

# One message for every failed login, so the response never reveals which
# accounts exist, are agents, are disabled, or had the right password.
INVALID_CREDENTIALS = "Incorrect email or password"
# Same idea for tokens: unknown user and disabled user look alike.
INVALID_TOKEN = "Invalid or expired token"

WRONG_CURRENT_PASSWORD = "Current password is incorrect"
NEW_PASSWORD_TOO_SHORT = f"New password must be at least {MIN_PASSWORD_LENGTH} characters"
NEW_PASSWORD_SAME = "New password must be different from the current password"
PASSWORD_TOO_LONG = f"Password must be at most {MAX_PASSWORD_BYTES} bytes"

# Password login only ever issues admin tokens (agents are refused below), and
# those expire. Agent tokens come from device_service.connect_device and don't.
ADMIN_TOKEN_EXPIRES = timedelta(hours=TOKEN_EXPIRE_HOURS)


@dataclass
class Login:
    """What a successful login produces."""
    user: models.User
    access_token: str


def login(db: Session, email: str, password: str) -> Login:
    """Password login. Raises Unauthorized(INVALID_CREDENTIALS) on any failure.

    The email is matched case-insensitively on both sides, so a row stored
    before emails were normalised (e.g. "Boss@X.test") can still log in.
    Password login is for admins only: agents pair their phone with a connect
    code (POST /devices/connect), which issues a device-bound token; a password
    token would not be device-bound and would escape "newest device wins".
    An agent, a disabled account, a missing password or a wrong one all fail
    the same way, and every failure runs one bcrypt check, so they also take
    about the same time.
    """
    user = (
        db.query(models.User)
        .filter(func.lower(models.User.email) == normalize_email(email))
        .first()
    )
    if not user or user.role == "agent" or not user.password_hash:
        # No real hash to check: check a dummy one so this is as slow as a
        # wrong password and doesn't reveal that the account is missing.
        dummy_verify_password(password)
        raise Unauthorized(INVALID_CREDENTIALS)
    if not verify_password(password, user.password_hash) or not user.is_active:
        raise Unauthorized(INVALID_CREDENTIALS)
    token = create_token(user_id=user.id, role=user.role, expires_in=ADMIN_TOKEN_EXPIRES)
    return Login(user=user, access_token=token)


def password_too_long(password: str) -> bool:
    """Whether bcrypt would ignore part of this password (over 72 bytes as UTF-8)."""
    return len(password.encode("utf-8")) > MAX_PASSWORD_BYTES


def change_password(db: Session, user: models.User, current_password: str, new_password: str) -> None:
    """Change the user's own password. Raises WrongPassword (a ValidationFailed)
    for a wrong current password, and ValidationFailed for a new one that is too short or too long (over 72 bytes),
    or one equal to the current one (checked in that order). Existing tokens
    stay valid. Commits."""
    if not verify_password(current_password, user.password_hash):
        raise WrongPassword(WRONG_CURRENT_PASSWORD)
    if len(new_password) < MIN_PASSWORD_LENGTH:
        raise ValidationFailed(NEW_PASSWORD_TOO_SHORT)
    if password_too_long(new_password):
        raise ValidationFailed(PASSWORD_TOO_LONG)
    if new_password == current_password:
        raise ValidationFailed(NEW_PASSWORD_SAME)

    user.password_hash = hash_password(new_password)
    db.commit()


def active_user(db: Session, user_id: str) -> models.User:
    """The user a valid token names, if they may still use it.

    Raises Unauthorized(INVALID_TOKEN) for an unknown or disabled user. The
    is_active check is the revocation mechanism: disabling a user instantly
    invalidates all their tokens.
    """
    user: Optional[models.User] = db.query(models.User).filter(models.User.id == user_id).first()
    if user is None or not user.is_active:
        raise Unauthorized(INVALID_TOKEN)
    return user
