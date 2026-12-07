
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
from app.core.employee_code import normalize_employee_code
from app.core.security import hash_password
from app.services import connect_code
from app.services.errors import Conflict, NotFound, ValidationFailed
from app.services.user_email import email_taken, normalize_email

PASSWORD_TOO_SHORT = f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
EMAIL_TAKEN = "A user with this email already exists"
EMPLOYEE_CODE_TAKEN = "This employee code is already assigned to another agent"
EMPLOYEE_CODE_IMMUTABLE = "An assigned employee code cannot be changed or cleared"
AGENT_NOT_FOUND = "Agent not found"

# The DB's unique constraint on users.email (see alembic 0001_baseline).
EMAIL_UNIQUE_CONSTRAINT = "users_email_key"

# The existing DB unique index is retained for compatibility.
# It stores the company employee code in users.workpulse_employee_id.
EMPLOYEE_CODE_UNIQUE_CONSTRAINT = "uq_users_workpulse_employee_id"


def _check_password(password: Optional[str]) -> None:
    # Only a supplied password is checked; None/"" means "no password" or
    # "keep the current one", depending on the caller.
    if password and len(password) < MIN_PASSWORD_LENGTH:
        raise ValidationFailed(PASSWORD_TOO_SHORT)


def _normalize_employee_code(employee_code: Optional[str]) -> Optional[str]:
    """The shared rules (app.core.employee_code), failing as ValidationFailed.

    The routes' schemas already normalized the code (a 422 if invalid); this
    keeps the same rules for callers that skip the schemas.
    """
    try:
        return normalize_employee_code(employee_code)
    except ValueError as e:
        raise ValidationFailed(str(e)) from e


def _check_employee_code(
    db: Session,
    employee_code: Optional[str],
    exclude_id: Optional[str] = None,
) -> None:
    if employee_code is None:
        return

    # Compare case-insensitively so existing lowercase records are respected.
    # Existing database values are not rewritten.
    query = db.query(models.User).filter(
        func.upper(models.User.workpulse_employee_id) == employee_code
    )

    if exclude_id is not None:
        query = query.filter(models.User.id != exclude_id)

    if query.first():
        raise Conflict(EMPLOYEE_CODE_TAKEN)


def _commit_user(db: Session) -> None:
    """Commit a user insert/update, turning an email clash into Conflict.

    Two requests with the same email can both pass email_taken() before either
    commits; the second then hits users_email_key. Any other integrity error
    is not ours to explain and is re-raised.
    """
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        diag = getattr(e.orig, "diag", None)
        constraint = getattr(diag, "constraint_name", None)

        if constraint == EMAIL_UNIQUE_CONSTRAINT:
            raise Conflict(EMAIL_TAKEN) from e

        if constraint == EMPLOYEE_CODE_UNIQUE_CONSTRAINT:
            raise Conflict(EMPLOYEE_CODE_TAKEN) from e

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


def create_agent(
    db: Session,
    name: str,
    email: str,
    password: Optional[str],
    employee_code: Optional[str] = None,
) -> models.User:
    # A password is optional now: agents pair their phone with a connect code.
    # One supplied anyway still has to meet the minimum length.
    _check_password(password)

    email = normalize_email(email)
    if email_taken(db, email):
        raise Conflict(EMAIL_TAKEN)

    employee_code = _normalize_employee_code(employee_code)
    _check_employee_code(db, employee_code)

    new_agent = models.User(
        name=name,
        email=email,
        password_hash=hash_password(password) if password else None,
        role="agent",
        is_active=True,
        connect_code=connect_code.unique_code(db),
        # Store the company employee code in the existing database column.
        workpulse_employee_id=employee_code,
    )
    db.add(new_agent)
    _commit_user(db)
    db.refresh(new_agent)
    return new_agent


def list_agents(db: Session) -> list[tuple[models.User, int]]:
    """Every agent (admins excluded) with their call count, ordered by name."""
    rows = (
        db.query(models.User, call_count_expr(models.User.id))
        .filter(models.User.role == "agent")
        .order_by(models.User.name)
        .all()
    )
    return [(u, n) for u, n in rows]


def get_agent(db: Session, agent_id: uuid.UUID, for_update: bool = False) -> models.User:
    # Only role='agent' users can be managed here — admins can't be edited/deleted.
    query = (
        db.query(models.User)
        .filter(models.User.id == str(agent_id), models.User.role == "agent")
    )
    if for_update:
        # SELECT ... FOR UPDATE: another transaction locking or updating this row
        # waits for our commit, then reads the committed row (READ COMMITTED).
        query = query.with_for_update().populate_existing()
    agent = query.first()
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
    employee_code: Optional[str] = None,
    update_employee_code: bool = False,
) -> tuple[models.User, int]:
    """Edit an agent; is_active=False/True is how they're disabled/enabled.

    An unmapped agent can receive an employee code. Once assigned, the mapping
    cannot be changed or cleared through this update operation.
    Omitting the field always preserves the current mapping.
    """
    should_update_employee_code = (
        update_employee_code or employee_code is not None
    )

    # A request that touches the employee code locks the agent's row until it
    # commits, so two simultaneous assignments run one after the other and the
    # second sees the first's code (and gets EMPLOYEE_CODE_IMMUTABLE).
    agent = get_agent(db, agent_id, for_update=should_update_employee_code)

    _check_password(password)

    email = normalize_email(email)
    if email_taken(db, email, exclude_id=agent.id):
        raise Conflict(EMAIL_TAKEN)

    if should_update_employee_code:
        employee_code = _normalize_employee_code(employee_code)

        current_code = agent.workpulse_employee_id

        if current_code is not None:
            # Compare normalized values, but preserve the original stored value.
            if employee_code is None or employee_code != current_code.strip().upper():
                raise Conflict(EMPLOYEE_CODE_IMMUTABLE)

        else:
            _check_employee_code(
                db,
                employee_code,
                exclude_id=agent.id,
            )

    agent.name = name
    agent.email = email

    if password:
        agent.password_hash = hash_password(password)

    if is_active is not None:
        agent.is_active = is_active

    if should_update_employee_code and agent.workpulse_employee_id is None:
        agent.workpulse_employee_id = employee_code

    _commit_user(db)
    db.refresh(agent)

    return agent, call_count(db, agent)


def regenerate_connect_code(
    db: Session,
    agent_id: uuid.UUID,
) -> tuple[models.User, int]:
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

    n = call_count(db, agent)
    if n > 0:
        raise Conflict(
            f"Cannot delete: this agent has {n} calls. Disable them instead."
        )

    db.query(models.Device).filter(
        models.Device.user_id == agent.id
    ).delete(synchronize_session=False)

    db.query(models.User).filter(
        models.User.id == agent.id
    ).delete(synchronize_session=False)

    db.commit()
