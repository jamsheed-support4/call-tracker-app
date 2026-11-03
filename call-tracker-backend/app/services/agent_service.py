"""Agent management: create, list, edit (incl. enable/disable), regenerate the
connect code, delete.

Takes a DB session and plain values, never FastAPI types. Failures are raised
as app.services.errors exceptions; the /admin/agents routes map them to HTTP.
Each write function commits its own change, exactly once.
"""
import uuid
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.core.constants import MIN_PASSWORD_LENGTH
from app.core.security import hash_password
from app.services import connect_code
from app.services.errors import Conflict, NotFound, ValidationFailed

PASSWORD_TOO_SHORT = f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
EMAIL_TAKEN = "A user with this email already exists"
AGENT_NOT_FOUND = "Agent not found"

# The DB's unique constraint on users.email (see alembic 0001_baseline).
EMAIL_UNIQUE_CONSTRAINT = "users_email_key"


def _check_password(password: Optional[str]) -> None:
    # Only a supplied password is checked; None/"" means "no password" or
    # "keep the current one", depending on the caller.
    if password and len(password) < MIN_PASSWORD_LENGTH:
        raise ValidationFailed(PASSWORD_TOO_SHORT)


def _email_taken(db: Session, email: str, exclude_id: Optional[str] = None) -> bool:
    """Whether another user already has this email. A friendly early check;
    the DB constraint is the real guarantee (see _commit_user)."""
    q = db.query(models.User.id).filter(models.User.email == email)
    if exclude_id is not None:
        q = q.filter(models.User.id != exclude_id)
    return q.first() is not None


def _commit_user(db: Session) -> None:
    """Commit a user insert/update, turning an email clash into Conflict.

    Two requests with the same email can both pass _email_taken before either
    commits; the second then hits users_email_key. Any other integrity error
    is not ours to explain and is re-raised.
    """
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        diag = getattr(e.orig, "diag", None)
        if getattr(diag, "constraint_name", None) == EMAIL_UNIQUE_CONSTRAINT:
            raise Conflict(EMAIL_TAKEN) from e
        raise


def call_count_expr(user_id):
    """SQL count of an agent's calls: the one definition every endpoint uses.

    A call counts if it is attributed to the agent (user_id) OR was recorded on
    one of the agent's devices. The device half matters for delete: deleting
    the agent removes their device rows, which calls.device_id references, so
    any such call must block the delete. Using the same count everywhere means
    the list never shows 0 for an agent that delete then refuses.

    `user_id` is a plain id, or models.User.id to correlate inside a query
    over users (see list_agents).
    """
    # correlate_except: any other table referenced (users, in list_agents)
    # comes from the enclosing query, never from this subquery's own FROM.
    agent_devices = (
        select(models.Device.id)
        .where(models.Device.user_id == user_id)
        .correlate_except(models.Device)
    )
    return (
        select(func.count(models.Call.id))
        .where(or_(
            models.Call.user_id == user_id,
            models.Call.device_id.in_(agent_devices),
        ))
        .correlate_except(models.Call)
        .scalar_subquery()
    )


def call_count(db: Session, agent: models.User) -> int:
    return db.scalar(select(call_count_expr(agent.id)))


def create_agent(db: Session, name: str, email: str, password: Optional[str]) -> models.User:
    # A password is optional now: agents pair their phone with a connect code.
    # One supplied anyway still has to meet the minimum length.
    _check_password(password)

    # Don't allow duplicate emails.
    if _email_taken(db, email.lower()):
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
    _commit_user(db)
    db.refresh(new_agent)
    return new_agent


def list_agents(db: Session) -> list[tuple[models.User, int]]:
    """Every agent (admins excluded) with their call count, ordered by name."""
    # A correlated count per agent; agents with 0 calls get 0.
    rows = (
        db.query(models.User, call_count_expr(models.User.id))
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
    if _email_taken(db, email, exclude_id=agent.id):
        raise Conflict(EMAIL_TAKEN)

    agent.name = name
    agent.email = email
    if password:
        agent.password_hash = hash_password(password)
    if is_active is not None:
        agent.is_active = is_active
    _commit_user(db)
    db.refresh(agent)

    return agent, call_count(db, agent)


def regenerate_connect_code(db: Session, agent_id: uuid.UUID) -> tuple[models.User, int]:
    """Issue a fresh connect code, invalidating the old one.

    Already-issued tokens are NOT affected — disable the agent for that.
    Returns the agent and their call count.
    """
    agent = get_agent(db, agent_id)
    agent.connect_code = connect_code.unique_code(db)
    db.commit()
    db.refresh(agent)

    return agent, call_count(db, agent)


def delete_agent(db: Session, agent_id: uuid.UUID) -> None:
    """Delete an agent and their device rows. Refused if they have any calls."""
    agent = get_agent(db, agent_id)

    # Block deletion if ANY call counts as this agent's (see call_count_expr).
    n = call_count(db, agent)
    if n > 0:
        raise Conflict(f"Cannot delete: this agent has {n} calls. Disable them instead.")

    # Zero calls: remove their device rows, then the agent. No calls/recordings touched.
    db.query(models.Device).filter(models.Device.user_id == agent.id).delete(synchronize_session=False)
    db.query(models.User).filter(models.User.id == agent.id).delete(synchronize_session=False)
    db.commit()
