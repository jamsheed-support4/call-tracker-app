"""Devices: pairing a phone with a connect code, registering it, the sync
heartbeat, and checking that a device-bound token belongs to the current phone.

Takes a DB session and plain values, never FastAPI types. Failures are raised
as app.services.errors exceptions; the routes (and get_current_user) map them
to HTTP. Rate limiting is not done here: it depends on the request IP, so it
stays in the /devices/connect route.
"""
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.core.security import create_token
from app.services import connect_code
from app.services.errors import Unauthorized

# Same text for an unknown code and a disabled agent, so the endpoint never
# confirms which codes exist.
INVALID_CONNECT_CODE = "Invalid or inactive connect code"
# A valid token for a phone that is no longer the user's active device, so the
# app can tell "re-pair me" from "bad token".
DEVICE_NOT_ACTIVE = "This device is no longer the active device for this account"

# The DB's one-device-per-user rule (see alembic 0002_unique_device_per_user).
DEVICE_UNIQUE_CONSTRAINT = "uq_devices_user_id"


@dataclass
class Pairing:
    """What a successful connect produces."""
    agent: models.User
    device: models.Device
    access_token: str


def _device_of(db: Session, user: models.User) -> Optional[models.Device]:
    return db.query(models.Device).filter(models.Device.user_id == user.id).first()


def _insert_device(db: Session, user: models.User, new_session: bool, **fields) -> Optional[models.Device]:
    """Create the user's device row and make it current. Commits.

    Returns None if another request inserted the user's device first (the
    insert hit uq_devices_user_id); the session is rolled back in that case.
    """
    new_device = models.Device(
        user_id=user.id,
        session_token=secrets.token_urlsafe(16) if new_session else None,
        **fields,
    )
    db.add(new_device)
    try:
        db.flush()
        user.current_device_id = new_device.id
        db.commit()
    except IntegrityError as e:
        db.rollback()
        diag = getattr(e.orig, "diag", None)
        if getattr(diag, "constraint_name", None) == DEVICE_UNIQUE_CONSTRAINT:
            return None
        raise
    db.refresh(new_device)
    return new_device


def upsert_device(
    db: Session,
    user: models.User,
    *,
    brand: Optional[str] = None,
    model: Optional[str] = None,
    android_version: Optional[str] = None,
    tracked_sim_id: Optional[str] = None,
    new_session: bool = False,
) -> models.Device:
    """One device per user: reuse the existing row if there is one, else create it.

    Whichever row the user ends up on is recorded as their current device. With
    new_session=True (a fresh pairing) the row also gets a brand-new session
    token, which is what invalidates any token bound to the previous pairing.
    A value left empty keeps what the existing row already has. Commits.

    Two requests for a user with no device can both try to create one; the
    database lets only the first through, and the other then reuses that row.
    """
    existing = _device_of(db, user)
    if existing is None:
        created = _insert_device(
            db, user, new_session,
            brand=brand, model=model,
            android_version=android_version, tracked_sim_id=tracked_sim_id,
        )
        if created is not None:
            return created
        # Lost the race: the other request's row is committed, so it is visible now.
        existing = _device_of(db, user)

    existing.brand = brand or existing.brand
    existing.model = model or existing.model
    existing.android_version = android_version or existing.android_version
    existing.tracked_sim_id = tracked_sim_id or existing.tracked_sim_id
    if new_session:
        existing.session_token = secrets.token_urlsafe(16)
    user.current_device_id = existing.id
    db.commit()
    return existing


def register_device(
    db: Session,
    user: models.User,
    *,
    brand: Optional[str] = None,
    model: Optional[str] = None,
    android_version: Optional[str] = None,
    tracked_sim_id: Optional[str] = None,
) -> models.Device:
    """Record the caller's phone details. Keeps the current pairing session, so
    the token used to call this stays valid."""
    return upsert_device(
        db, user,
        brand=brand, model=model,
        android_version=android_version, tracked_sim_id=tracked_sim_id,
    )


def connect_device(
    db: Session,
    code: Optional[str],
    *,
    brand: Optional[str] = None,
    model: Optional[str] = None,
    android_version: Optional[str] = None,
    tracked_sim_id: Optional[str] = None,
) -> Pairing:
    """Pair a phone using an agent's connect code.

    Raises Unauthorized (same message either way) for an unknown code or a
    disabled agent. On success the phone becomes the agent's current device
    with a fresh pairing session ("newest device wins": a previously paired
    phone's token stops validating), and gets a token bound to that session.
    """
    agent = (
        db.query(models.User)
        .filter(
            models.User.connect_code == connect_code.canonical(code),
            models.User.role == "agent",
        )
        .first()
    )
    if not agent or not agent.is_active:
        raise Unauthorized(INVALID_CONNECT_CODE)

    device = upsert_device(
        db, agent,
        brand=brand, model=model,
        android_version=android_version, tracked_sim_id=tracked_sim_id,
        new_session=True,
    )

    # Non-expiring and revoked by setting is_active=False; bound to this
    # pairing, so only this phone can use it.
    token = create_token(
        user_id=agent.id,
        role=agent.role,
        expires_in=None,
        device_id=device.id,
        device_session=device.session_token,
    )
    return Pairing(agent=agent, device=device, access_token=token)


def record_heartbeat(db: Session, user: models.User) -> Optional[datetime]:
    """Stamp the user's device as synced now. Returns the time (UTC), or None if
    the user has no device yet. Commits."""
    now = datetime.now(timezone.utc)
    updated = (
        db.query(models.Device)
        .filter(models.Device.user_id == user.id)
        .update({models.Device.last_synced_at: now}, synchronize_session=False)
    )
    db.commit()
    return now if updated else None


def check_device_binding(
    db: Session,
    user: models.User,
    claimed_device: Optional[str],
    claimed_session: Optional[str],
) -> None:
    """Reject a device-bound token that no longer belongs to the user's current
    phone. Raises Unauthorized(DEVICE_NOT_ACTIVE).

    Only tokens that carry the claims are checked. Tokens issued before device
    binding existed, and every admin token, have neither and pass.
    """
    if not (claimed_device or claimed_session):
        return
    # Newest device wins: pairing a new phone moves current_device_id and
    # rotates the device's session, so the previous phone's token stops here.
    if claimed_device and str(user.current_device_id or "") != str(claimed_device):
        raise Unauthorized(DEVICE_NOT_ACTIVE)
    if claimed_session:
        session_on_record = (
            db.query(models.Device.session_token)
            .filter(models.Device.id == (claimed_device or user.current_device_id))
            .scalar()
        )
        if not session_on_record or session_on_record != claimed_session:
            raise Unauthorized(DEVICE_NOT_ACTIVE)
