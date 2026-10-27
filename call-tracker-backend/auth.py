from datetime import datetime, timedelta, timezone
from typing import Optional

from jose import jwt, JWTError
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from pydantic_settings import BaseSettings

from database import get_db
import models

# --- password hashing ---
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def hash_password(plain: str) -> str:
    return pwd_context.hash(plain)

def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)

# --- tokens (JWT) ---
# The signing secret comes from the environment only (Render env var in production,
# .env locally) — there is deliberately no fallback value, so the app cannot start
# with a placeholder secret and silently sign tokens anyone could forge.
class _AuthSettings(BaseSettings):
    secret_key: Optional[str] = None

    class Config:
        env_file = ".env"
        extra = "ignore"


SECRET_KEY = _AuthSettings().secret_key
if not SECRET_KEY:
    raise RuntimeError(
        "SECRET_KEY is not set. Set it as an environment variable (Render) or in "
        "call-tracker-backend/.env for local development. No default is provided."
    )

ALGORITHM = "HS256"
TOKEN_EXPIRE_HOURS = 12

# Device-binding claims (agent tokens only):
#   did - the device row the token was issued for
#   dsn - that device's pairing session, rotated every time a phone pairs
# Both are optional. A token without them is NOT device-bound and is accepted as
# before — that is what keeps already-issued agent tokens and all admin tokens
# working after this change.
CLAIM_DEVICE_ID = "did"
CLAIM_DEVICE_SESSION = "dsn"

# expires_in=None issues a token with no "exp" claim (never expires).
# Such tokens are still revoked by get_current_user's is_active check.
def create_token(
    user_id: str,
    role: str,
    expires_in: Optional[timedelta] = timedelta(hours=TOKEN_EXPIRE_HOURS),
    device_id: Optional[str] = None,
    device_session: Optional[str] = None,
) -> str:
    payload = {"sub": user_id, "role": role}
    # Admin tokens (and anything issued without a device) carry no device claims.
    if device_id:
        payload[CLAIM_DEVICE_ID] = device_id
    if device_session:
        payload[CLAIM_DEVICE_SESSION] = device_session
    if expires_in is not None:
        payload["exp"] = datetime.now(timezone.utc) + expires_in
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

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