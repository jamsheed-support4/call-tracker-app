"""Devices: pairing a phone with a connect code, registering it, the sync
heartbeat, and checking that a device-bound token belongs to the current phone.

One row per pairing: every connect creates a new device row and deactivates
the user's previous one (deactivated_at), because nothing the app sends tells
"same phone again" from "different or reset phone". Old rows stay, so their
calls keep pointing at them. A user has at most one active row (the DB's
uq_devices_user_active), and users.current_device_id points at it.

Takes a DB session and plain values, never FastAPI types. Failures are raised
as app.services.errors exceptions; the routes (and get_current_user) map them
to HTTP. Rate limiting is not done here: it depends on the request IP, so it
stays in the /devices/connect route.
"""
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.core.constants import IST
from app.core.security import create_token
from app.core import clock
from app.services import agent_status_service, connect_code
from app.services.errors import Unauthorized

# Same text for an unknown code and a disabled agent, so the endpoint never
# confirms which codes exist.
INVALID_CONNECT_CODE = "Invalid or inactive connect code"
# A valid token (or device id) for a phone that is no longer the user's active
# device, so the app can tell "re-pair me" from "bad token".
DEVICE_NOT_ACTIVE = "This device is no longer the active device for this account"

# Furthest back a newly paired phone is asked to resume syncing from.
RESUME_MAX_LOOKBACK = timedelta(days=30)

# The DB's one-active-device-per-user rule (see alembic 0002_one_active_device_per_user).
ACTIVE_DEVICE_UNIQUE_INDEX = "uq_devices_user_active"


@dataclass
class Pairing:
    """What a successful connect produces."""
    agent: models.User
    device: models.Device
    access_token: str
    resume_from: Optional[datetime] = None  # see resume_from()


def active_device_filter(user_id):
    """SQL condition: the user's active device row(s) (at most one exists)."""
    return (models.Device.user_id == user_id) & models.Device.deactivated_at.is_(None)


def active_device(db: Session, user: models.User) -> Optional[models.Device]:
    return db.query(models.Device).filter(active_device_filter(user.id)).first()


def _insert_device(db: Session, user: models.User, **fields) -> Optional[models.Device]:
    """Create the user's active device row and make it current. Commits.

    Returns None if another request created the user's active device first (the
    insert hit uq_devices_user_active); the session is rolled back in that case.
    """
    new_device = models.Device(user_id=user.id, **fields)
    db.add(new_device)
    try:
        db.flush()
        user.current_device_id = new_device.id
        db.commit()
    except IntegrityError as e:
        db.rollback()
        diag = getattr(e.orig, "diag", None)
        if getattr(diag, "constraint_name", None) == ACTIVE_DEVICE_UNIQUE_INDEX:
            return None
        raise
    db.refresh(new_device)
    return new_device


def register_device(
    db: Session,
    user: models.User,
    *,
    brand: Optional[str] = None,
    model: Optional[str] = None,
    android_version: Optional[str] = None,
    tracked_sim_id: Optional[str] = None,
    recording_sources: Optional[dict] = None,
) -> models.Device:
    """Record the caller's phone details on their active device, creating one
    (without a pairing session) if they have none. A value left empty keeps
    what the row already has. Never starts a new pairing, so the token used to
    call this stays valid. Commits.

    Only for sessions from before connect codes (connect already creates the
    row). Two requests for a user with no device can both try to create one;
    the database lets only the first through, and the other then uses that row.
    """
    existing = active_device(db, user)
    if existing is None:
        created = _insert_device(
            db, user,
            brand=brand, model=model,
            android_version=android_version, tracked_sim_id=tracked_sim_id,
            recording_sources=recording_sources,
        )
        if created is not None:
            return created
        # Lost the race: the other request's row is committed, so it is visible now.
        existing = active_device(db, user)

    existing.brand = brand or existing.brand
    existing.model = model or existing.model
    existing.android_version = android_version or existing.android_version
    existing.tracked_sim_id = tracked_sim_id or existing.tracked_sim_id
    if recording_sources is not None:
        existing.recording_sources = recording_sources
    user.current_device_id = existing.id
    db.commit()
    return existing


def _pair_new_device(db: Session, user: models.User, **fields) -> models.Device:
    """Deactivate the user's active device (if any) and create a new active one
    with a fresh pairing session, as one transaction. Commits.

    The user's row is locked first, so concurrent pairings of the same agent
    run one after the other: each deactivates the one before, and the last one
    ends up active. uq_devices_user_active backs this up in the database.
    """
    db.query(models.User).filter(models.User.id == user.id) \
        .with_for_update().populate_existing().one()
    db.query(models.Device).filter(active_device_filter(user.id)).update(
        {models.Device.deactivated_at: datetime.now(timezone.utc)}, synchronize_session=False,
    )
    device = models.Device(user_id=user.id, session_token=secrets.token_urlsafe(16), **fields)
    db.add(device)
    db.flush()
    user.current_device_id = device.id
    db.commit()
    db.refresh(device)
    return device


def resume_from(db: Session, user_id, now: Optional[datetime] = None) -> Optional[datetime]:
    """Where a newly paired phone should start reading its call log, so calls
    made while the app wasn't syncing (reinstall, new phone) are not lost.

    The start time of the agent's most recent stored call (on any of their
    device rows), but never more than RESUME_MAX_LOOKBACK before now, and never
    after now (a phone with its clock ahead can't push it into the future).
    None if the agent has no calls yet: a new employee's phone starts from now
    and never uploads their personal history. Returned in IST.
    """
    latest = (
        db.query(func.max(models.Call.started_at))
        .filter(models.Call.user_id == user_id)
        .scalar()
    )
    if latest is None:
        return None
    now = now or datetime.now(timezone.utc)
    return min(max(latest, now - RESUME_MAX_LOOKBACK), now).astimezone(IST)


def connect_device(
    db: Session,
    code: Optional[str],
    *,
    brand: Optional[str] = None,
    model: Optional[str] = None,
    android_version: Optional[str] = None,
    tracked_sim_id: Optional[str] = None,
    recording_sources: Optional[dict] = None,
) -> Pairing:
    """Pair a phone using an agent's connect code.

    Raises Unauthorized (same message either way) for an unknown code or a
    disabled agent. On success the phone gets a new device row, which becomes
    the agent's active and current device ("newest device wins": the previous
    row is deactivated and its phone's token stops validating), a token
    bound to that row and its session, and resume_from (see resume_from()).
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

    device = _pair_new_device(
        db, agent,
        brand=brand, model=model,
        android_version=android_version, tracked_sim_id=tracked_sim_id,
        recording_sources=recording_sources,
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
    return Pairing(agent=agent, device=device, access_token=token,
                   resume_from=resume_from(db, agent.id))


# DeviceStatus fields stored as device columns of the same name.
DEVICE_STATUS_COLUMNS = ("app_version", "app_build", "android_version", "sdk_int",
                         "manufacturer", "model", "permissions")


def record_heartbeat(
    db: Session, user: models.User, *, recording_sources: Optional[dict] = None,
    app_version: Optional[str] = None, contacts_permission: Optional[bool] = None,
    device_status: Optional[dict] = None,
) -> Optional[datetime]:
    """Stamp the user's active device as seen now ("last seen"; replaced phones
    keep their last stamp), and store recording_sources / app_version /
    contacts_permission / device_status on it when reported (None keeps what
    it has). device_status is DeviceStatus.stored(): its reported fields
    replace the matching columns (its app_version wins over the top-level
    one, its permissions replace the stored set and fill contacts_permission
    from "contacts"), and device_status_at is stamped. Also ends the agent's
    open offline episode. Any hour, any day: office hours never block this.
    Returns the time (UTC), or None if the user has no active device. Commits."""
    now = clock.now()
    values = {models.Device.last_synced_at: now}
    if recording_sources is not None:
        values[models.Device.recording_sources] = recording_sources
    if app_version is not None:
        values[models.Device.app_version] = app_version
    if contacts_permission is not None:
        values[models.Device.contacts_permission] = contacts_permission
    if device_status is not None:
        for name in DEVICE_STATUS_COLUMNS:
            if device_status.get(name) is not None:
                values[getattr(models.Device, name)] = device_status[name]
        contacts = (device_status.get("permissions") or {}).get("contacts")
        if isinstance(contacts, bool):
            values[models.Device.contacts_permission] = contacts
        values[models.Device.device_status_at] = now
    updated = (
        db.query(models.Device)
        .filter(active_device_filter(user.id))
        .update(values, synchronize_session=False)
    )
    if updated:
        agent_status_service.note_seen(db, user.id, now)
    db.commit()
    return now if updated else None


def mark_seen(db: Session, user: models.User) -> Optional[datetime]:
    """The phone synced calls or uploaded a recording: update last seen the
    same way a heartbeat does (two cheap indexed statements). Commits."""
    return record_heartbeat(db, user)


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
    # Newest device wins: pairing a new phone moves current_device_id to a new
    # row, so the previous phone's token stops here.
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
