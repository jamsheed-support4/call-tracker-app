from datetime import datetime, timedelta, timezone
from typing import Optional

from jose import jwt
from passlib.context import CryptContext

from app.core.config import _AuthSettings


# --- password hashing ---
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def hash_password(plain: str) -> str:
    return pwd_context.hash(plain)

def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)

# A bcrypt hash of a random throwaway string nobody knows, at the same cost (12)
# as real hashes. Checking against it costs as much as a real check, so a login
# for an unknown email takes about as long as one for a real account.
DUMMY_PASSWORD_HASH = "$2b$12$D5mmS5VBz4NxiXVLm0S4LOJU6HFSzK9vzNbajIs6FPxGy0NHQvFWS"

def dummy_verify_password(plain: str) -> None:
    """Spend the time of a real password check, with no usable result."""
    pwd_context.verify(plain, DUMMY_PASSWORD_HASH)


# --- tokens (JWT) ---
# The signing secret comes from the environment only (Render env var in production,
# .env locally) — there is deliberately no fallback value, so the app cannot start
# with a placeholder secret and silently sign tokens anyone could forge.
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
