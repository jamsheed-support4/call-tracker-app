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
    # Password login is for admins only. Agents pair their phone with a connect
    # code (POST /devices/connect), which issues a device-bound token; a password
    # token would not be device-bound and would escape "newest device wins".
    # An agent, a disabled account, a missing password or a wrong one all fail
    # the same way, so the response never reveals which accounts are agents,
    # which are disabled, or that a disabled account's password was right.
    if (
        not user
        or user.role == "agent"
        or not user.password_hash
        or not verify_password(form.password, user.password_hash)
        or not user.is_active
    ):
        rate_limit.record_failure(ip)
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    token = create_token(user_id=user.id, role=user.role)
    rate_limit.reset(ip)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user.id, "name": user.name, "email": user.email, "role": user.role},
    }
