from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db
from app.core import rate_limit
from app.core.security import create_token, verify_password

router = APIRouter()


@router.post("/auth/login")
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    # Throttle gate: too many recent failures from this IP -> 429 before any lookup.
    ip = rate_limit.client_ip(request)
    wait = rate_limit.retry_after(ip)
    if wait:
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Please try again in a few minutes.",
            headers={"Retry-After": str(wait)},
        )
    user = db.query(models.User).filter(models.User.email == form.username.lower()).first()
    # password_hash is NULL for agents onboarded by connect code — such an account
    # can never be logged into with a password, so fail it like a wrong password.
    if not user or not user.password_hash or not verify_password(form.password, user.password_hash):
        rate_limit.record_failure(ip)
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account disabled")
    # Agents (phone app) get a non-expiring token so background sync never stops;
    # disabling the agent (is_active=False) revokes it. Admins keep the 12h expiry.
    if user.role == "agent":
        token = create_token(user_id=user.id, role=user.role, expires_in=None)
    else:
        token = create_token(user_id=user.id, role=user.role)
    rate_limit.reset(ip)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user.id, "name": user.name, "email": user.email, "role": user.role},
    }
