from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_current_user, get_db
from app.core import rate_limit
from app.schemas.devices import ConnectIn, DeviceIn
from app.services import device_service
from app.services.errors import Unauthorized

router = APIRouter()


@router.post("/devices/register")
def register_device(
    device: DeviceIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return {"device_id": device_service.register_device(db, user, **device.model_dump()).id}


@router.post("/devices/connect")
def connect_device(
    data: ConnectIn,
    request: Request,
    db: Session = Depends(get_db),
):
    """Pair a phone using the agent's connect code — no email or password needed.

    Public, like /auth/login: the code IS the credential, so this is rate-limited
    per IP, in its own bucket (20 failures per 15 minutes, separate from login's).
    Every failure returns the same generic error (an unknown code and a disabled
    agent must be indistinguishable, or the endpoint would confirm which codes
    exist).
    """
    ip = rate_limit.client_ip(request)
    wait = rate_limit.connect.retry_after(ip)
    if wait:
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Please try again in a few minutes.",
            headers={"Retry-After": str(wait)},
        )

    device = data.device or DeviceIn()
    try:
        pairing = device_service.connect_device(db, data.connect_code, **device.model_dump())
    except Unauthorized as e:
        rate_limit.connect.record_failure(ip)
        raise HTTPException(status_code=401, detail=e.message) from e

    rate_limit.connect.reset(ip)
    agent = pairing.agent
    return {
        "access_token": pairing.access_token,
        "token_type": "bearer",
        "user": {"id": agent.id, "name": agent.name, "email": agent.email, "role": agent.role},
        "device_id": pairing.device.id,
        # Where the app should start reading its call log; null = from now.
        "resume_from": pairing.resume_from,
    }
