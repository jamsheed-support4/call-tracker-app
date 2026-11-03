"""Agent management: create, list, edit (incl. enable/disable), regenerate the
connect code, delete.

Takes a DB session and plain values, never FastAPI types. Failures are raised
as app.services.errors exceptions; the /admin/agents routes map them to HTTP.
Each write function commits its own change, exactly once.
"""
import uuid
from typing import Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import models
from app.core.constants import MIN_PASSWORD_LENGTH
from app.core.security import hash_password
from app.services import connect_code
from app.services.errors import Conflict, NotFound, ValidationFailed

PASSWORD_TOO_SHORT = f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
EMAIL_TAKEN = "A user with this email already exists"
AGENT_NOT_FOUND = "Agent not found"


def _check_password(password: Optional[str]) -> None:
    # Only a supplied password is checked; None/"" means "no password" or
    # "keep the current one", depending on the caller.
    if password and len(password) < MIN_PASSWORD_LENGTH:
        raise ValidationFailed(PASSWORD_TOO_SHORT)


def _call_count(db: Session, agent: models.User) -> int:
    return db.query(func.count(models.Call.id)).filter(models.Call.user_id == agent.id).scalar()


def create_agent(db: Session, name: str, email: str, password: Optional[str]) -> models.User:
    # A password is optional now: agents pair their phone with a connect code.
    # One supplied anyway still has to meet the minimum length.
    _check_password(password)

    # Don't allow duplicate emails.
    existing = db.query(models.User).filter(models.User.email == email.lower()).first()
    if existing:
        raise Conflict(EMAIL_TAKEN)

    new_agent = models.User(
        name=name,
        email=email.lower(),
        password_hash=hash_password(password) if password else None,
        role="agent",
        is_active=True,
        connect_code=connect_code.unique_code(db),
    )
    db.add(new_agent)
    db.commit()
    db.refresh(new_agent)
    return new_agent


def list_agents(db: Session) -> list[tuple[models.User, int]]:
    """Every agent (admins excluded) with their call count, ordered by name."""
    # One grouped count over calls, outer-joined so agents with 0 calls still appear.
    counts = (
        db.query(models.Call.user_id, func.count(models.Call.id).label("call_count"))
        .group_by(models.Call.user_id)
        .subquery()
    )
    rows = (
        db.query(models.User, func.coalesce(counts.c.call_count, 0))
        .outerjoin(counts, counts.c.user_id == models.User.id)
        .filter(models.User.role == "agent")
        .order_by(models.User.name)
        .all()
    )
    return [(u, n) for u, n in rows]


def get_agent(db: Session, agent_id: uuid.UUID) -> models.User:
    # Only role='agent' users can be managed here — admins can't be edited/deleted.
    agent = (
        db.query(models.User)
        .filter(models.User.id == str(agent_id), models.User.role == "agent")
        .first()
    )
    if not agent:
        raise NotFound(AGENT_NOT_FOUND)
    return agent


def update_agent(
    db: Session,
    agent_id: uuid.UUID,
    name: str,
    email: str,
    password: Optional[str] = None,
    is_active: Optional[bool] = None,
) -> tuple[models.User, int]:
    """Edit an agent; is_active=False/True is how they're disabled/enabled.

    Returns the agent and their call count.
    """
    agent = get_agent(db, agent_id)

    # Blank/omitted password means "leave it unchanged"; only a new one is checked.
    _check_password(password)

    # The new email must not belong to a DIFFERENT user.
    email = email.lower()
    clash = (
        db.query(models.User)
        .filter(models.User.email == email, models.User.id != agent.id)
        .first()
    )
    if clash:
        raise Conflict(EMAIL_TAKEN)

    agent.name = name
    agent.email = email
    if password:
        agent.password_hash = hash_password(password)
    if is_active is not None:
        agent.is_active = is_active
    db.commit()
    db.refresh(agent)

    return agent, _call_count(db, agent)


def regenerate_connect_code(db: Session, agent_id: uuid.UUID) -> tuple[models.User, int]:
    """Issue a fresh connect code, invalidating the old one.

    Already-issued tokens are NOT affected — disable the agent for that.
    Returns the agent and their call count.
    """
    agent = get_agent(db, agent_id)
    agent.connect_code = connect_code.unique_code(db)
    db.commit()
    db.refresh(agent)

    return agent, _call_count(db, agent)


def delete_agent(db: Session, agent_id: uuid.UUID) -> None:
    """Delete an agent and their device rows. Refused if they have any calls."""
    agent = get_agent(db, agent_id)

    # Block deletion if ANY call belongs to this agent — either by user_id, or
    # recorded on one of their devices (deleting that device would orphan the call).
    agent_devices = db.query(models.Device.id).filter(models.Device.user_id == agent.id)
    call_count = (
        db.query(func.count(models.Call.id))
        .filter(or_(
            models.Call.user_id == agent.id,
            models.Call.device_id.in_(agent_devices),
        ))
        .scalar()
    )
    if call_count > 0:
        raise Conflict(f"Cannot delete: this agent has {call_count} calls. Disable them instead.")

    # Zero calls: remove their device rows, then the agent. No calls/recordings touched.
    db.query(models.Device).filter(models.Device.user_id == agent.id).delete(synchronize_session=False)
    db.query(models.User).filter(models.User.id == agent.id).delete(synchronize_session=False)
    db.commit()
