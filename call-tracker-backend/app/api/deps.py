import secrets
import uuid
from typing import Optional

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import APIKeyHeader, OAuth2PasswordBearer
from jose import jwt, JWTError
from sqlalchemy.orm import Session

from app import models
from app.core import config
from app.core.security import (
    ALGORITHM, CLAIM_DEVICE_ID, CLAIM_DEVICE_SESSION, SECRET_KEY,
)
from app.db.session import SessionLocal
from app.services import auth_service, device_service
from app.services.errors import Unauthorized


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
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if user_id is None:
            raise cred_error
    except JWTError:
        raise cred_error

    # Unknown or disabled user -> same 401. The is_active check inside is the
    # revocation mechanism: disabling a user instantly invalidates their tokens.
    try:
        user = auth_service.active_user(db, user_id)
    except Unauthorized as e:
        raise cred_error from e

    # --- device binding ("newest device wins") ---
    # Tokens without device claims (admin tokens, pre-binding agent tokens) pass.
    # A stale one gets its own message, so the app can tell "re-pair me" from
    # "bad token".
    try:
        device_service.check_device_binding(
            db, user,
            claimed_device=payload.get(CLAIM_DEVICE_ID),
            claimed_session=payload.get(CLAIM_DEVICE_SESSION),
        )
    except Unauthorized as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=e.message,
            headers={"WWW-Authenticate": "Bearer"},
        ) from e

    return user

# --- admin-only gate ---
def require_admin(user: models.User = Depends(get_current_user)) -> models.User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


# --- integration API keys (server-to-server: CRM and WorkPulse, /integrations/*) ---
# Completely separate from logins: these routes never look at a bearer token,
# and no other route looks at X-API-Key.
# Its own OpenAPI scheme name: with the default ("APIKeyHeader"), shared with
# internal_jobs' X-Internal-Job-Token header, the spec documented that header here.
integration_key_header = APIKeyHeader(
    name="X-API-Key", scheme_name="IntegrationAPIKey", auto_error=False)

INTEGRATIONS_DISABLED = "Integration API is not enabled"
INVALID_API_KEY = "Invalid or missing API key"
SCOPE_NOT_GRANTED = "This API key may not use this endpoint"


def require_integration_key(
    api_key: Optional[str] = Security(integration_key_header),
) -> str:
    """The client whose key was sent (config.INTEGRATION_CRM or
    INTEGRATION_WORKPULSE). Each route then checks that client's scope
    (require_integration_scope)."""
    keys = config.integration_settings.client_keys()
    if not keys:
        # No key configured: the API is off, not open.
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail=INTEGRATIONS_DISABLED)
    # Compared as bytes: compare_digest refuses non-ASCII str (a TypeError, i.e. a 500).
    # Every key is compared (no early exit).
    sent = (api_key or "").encode("utf-8")
    matched = [client for client, key in keys.items()
               if secrets.compare_digest(sent, key.encode("utf-8"))]
    if not api_key or not matched:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=INVALID_API_KEY)
    return matched[0]  # both keys set to one value: the CRM, which comes first


def require_integration_scope(scope: str):
    """A route dependency: 403 unless the calling client holds `scope`
    (config.IntegrationSettings.scopes). Returns the client."""
    def check(client: str = Depends(require_integration_key)) -> str:
        if scope not in config.integration_settings.scopes(client):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=SCOPE_NOT_GRANTED)
        return client
    return check
