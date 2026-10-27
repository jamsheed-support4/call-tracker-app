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

# expires_in=None issues a token with no "exp" claim (never expires).
# Such tokens are still revoked by get_current_user's is_active check.
def create_token(
    user_id: str,
    role: str,
    expires_in: Optional[timedelta] = timedelta(hours=TOKEN_EXPIRE_HOURS),
) -> str:
    payload = {"sub": user_id, "role": role}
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
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if user_id is None:
            raise cred_error
    except JWTError:
        raise cred_error

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if user is None or not user.is_active:
        raise cred_error
    return user

# --- admin-only gate ---
def require_admin(user: models.User = Depends(get_current_user)) -> models.User:
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user