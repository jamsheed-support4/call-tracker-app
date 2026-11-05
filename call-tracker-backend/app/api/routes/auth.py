from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core import rate_limit
from app.services import auth_service
from app.services.errors import Unauthorized

router = APIRouter()


@router.post("/auth/login")
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    # Throttle gate: too many recent failures from this IP -> 429 before any lookup.
    ip = rate_limit.client_ip(request)
    wait = rate_limit.login.retry_after(ip)
    if wait:
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Please try again in a few minutes.",
            headers={"Retry-After": str(wait)},
        )
    try:
        result = auth_service.login(db, form.username, form.password)
    except Unauthorized as e:
        rate_limit.login.record_failure(ip)
        raise HTTPException(status_code=401, detail=e.message) from e
    rate_limit.login.reset(ip)
    user = result.user
    return {
        "access_token": result.access_token,
        "token_type": "bearer",
        "user": {"id": user.id, "name": user.name, "email": user.email, "role": user.role},
    }
