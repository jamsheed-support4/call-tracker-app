import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import jwt, JWTError
from sqlalchemy.orm import Session

from app import models
from app.core.security import (
    ALGORITHM, CLAIM_DEVICE_ID, CLAIM_DEVICE_SESSION, SECRET_KEY,
)
from app.db.session import SessionLocal


def require_uuid(value: str, name: str) -> str:
    """Reject a malformed id with a 422 before it reaches the database (where it
    would be an unhandled error, i.e. a 500). Returns the canonical form."""
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=422, detail=f"{name} must be a valid UUID")


# FastAPI calls this to hand each request a database session, then close it.
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# This tells FastAPI where the login endpoint is, so /docs shows an Authorize button.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")


# --- the gatekeeper: turns a token into the current user ---
def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> models.User:
    cred_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    # Distinct message for a valid token belonging to a phone that is no longer the
    # user's active device, so the app can tell "re-pair me" from "bad token".
    device_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="This device is no longer the active device for this account",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if user_id is None:
            raise cred_error
    except JWTError:
        raise cred_error

    user = db.query(models.User).filter(models.User.id == user_id).first()
    # Unchanged revocation check: disabling a user instantly invalidates their tokens.
    if user is None or not user.is_active:
        raise cred_error

    # --- device binding ---
    # Only tokens that actually carry the claims are checked. Tokens issued before
    # device binding existed, and every admin token, have no claims and fall
    # straight through to the behaviour above.
    claimed_device = payload.get(CLAIM_DEVICE_ID)
    claimed_session = payload.get(CLAIM_DEVICE_SESSION)
    if claimed_device or claimed_session:
        # Newest device wins: pairing a new phone moves current_device_id and
        # rotates the device's session, so the previous phone's token stops here.
        if claimed_device and str(user.current_device_id or "") != str(claimed_device):
            raise device_error
        if claimed_session:
            session_on_record = (
                db.query(models.Device.session_token)
                .filter(models.Device.id == (claimed_device or user.current_device_id))
                .scalar()
            )
            if not session_on_record or session_on_record != claimed_session:
                raise device_error

    return user

# --- admin-only gate ---
def require_admin(user: models.User = Depends(get_current_user)) -> models.User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user
