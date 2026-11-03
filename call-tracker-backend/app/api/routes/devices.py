import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_current_user, get_db
from app.core import rate_limit
from app.core.security import create_token
from app.schemas.devices import ConnectIn, DeviceIn
from app.services import connect_code

router = APIRouter()


def upsert_device(
    db: Session,
    user: models.User,
    device: DeviceIn,
    new_session: bool = False,
) -> models.Device:
    """One device per user: reuse the existing row if there is one, else create it.

    Whichever row the user ends up on is recorded as their current device. With
    new_session=True (a fresh pairing) the row also gets a brand-new session
    token, which is what invalidates any token bound to the previous pairing.
    """
    existing = db.query(models.Device).filter(models.Device.user_id == user.id).first()
    if existing:
        existing.brand = device.brand or existing.brand
        existing.model = device.model or existing.model
        existing.android_version = device.android_version or existing.android_version
        existing.tracked_sim_id = device.tracked_sim_id or existing.tracked_sim_id
        if new_session:
            existing.session_token = secrets.token_urlsafe(16)
        user.current_device_id = existing.id
        db.commit()
        return existing

    new_device = models.Device(
        user_id=user.id,
        brand=device.brand,
        model=device.model,
        android_version=device.android_version,
        tracked_sim_id=device.tracked_sim_id,
        session_token=secrets.token_urlsafe(16) if new_session else None,
    )
    db.add(new_device)
    db.flush()
    user.current_device_id = new_device.id
    db.commit()
    db.refresh(new_device)
    return new_device


@router.post("/devices/register")
def register_device(
    device: DeviceIn,
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return {"device_id": upsert_device(db, user, device).id}


@router.post("/devices/connect")
def connect_device(
    data: ConnectIn,
    request: Request,
    db: Session = Depends(get_db),
):
    """Pair a phone using the agent's connect code — no email or password needed.

    Public, like /auth/login: the code IS the credential, so this is rate-limited
    per IP and every failure returns the same generic error (an unknown code and a
    disabled agent must be indistinguishable, or the endpoint would confirm which
    codes exist).
    """
    ip = rate_limit.client_ip(request)
    wait = rate_limit.retry_after(ip)
    if wait:
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Please try again in a few minutes.",
            headers={"Retry-After": str(wait)},
        )

    invalid = HTTPException(status_code=401, detail="Invalid or inactive connect code")

    code = connect_code.canonical(data.connect_code)
    agent = (
        db.query(models.User)
        .filter(
            models.User.connect_code == code,
            models.User.role == "agent",
        )
        .first()
    )
    if not agent or not agent.is_active:
        rate_limit.record_failure(ip)
        raise invalid

    # new_session=True: this phone becomes the agent's current device and gets a
    # fresh pairing session, so a previously paired phone's token stops validating.
    device = upsert_device(db, agent, data.device or DeviceIn(), new_session=True)

    # As before: non-expiring and revoked by setting is_active=False — now also
    # bound to this pairing, so only this phone can use it.
    token = create_token(
        user_id=agent.id,
        role=agent.role,
        expires_in=None,
        device_id=device.id,
        device_session=device.session_token,
    )
    rate_limit.reset(ip)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": agent.id, "name": agent.name, "email": agent.email, "role": agent.role},
        "device_id": device.id,
    }
