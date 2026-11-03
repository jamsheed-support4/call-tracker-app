import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db, require_admin
from app.core.constants import MIN_PASSWORD_LENGTH
from app.core.security import hash_password
from app.schemas.agents import AgentIn, AgentOut, AgentUpdate
from app.services import connect_code

router = APIRouter()


@router.post("/admin/agents", response_model=AgentOut)
def create_agent(
    agent: AgentIn,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    # A password is optional now: agents pair their phone with a connect code.
    # One supplied anyway still has to meet the minimum length.
    if agent.password and len(agent.password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters",
        )

    # Don't allow duplicate emails.
    existing = db.query(models.User).filter(models.User.email == agent.email.lower()).first()
    if existing:
        raise HTTPException(status_code=400, detail="A user with this email already exists")

    new_agent = models.User(
        name=agent.name,
        email=agent.email.lower(),
        password_hash=hash_password(agent.password) if agent.password else None,
        role="agent",
        is_active=True,
        connect_code=connect_code.unique_code(db),
    )
    db.add(new_agent)
    db.commit()
    db.refresh(new_agent)
    return new_agent


@router.get("/admin/agents", response_model=list[AgentOut])
def list_agents(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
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
    return [
        AgentOut.model_validate(u).model_copy(update={"call_count": n})
        for u, n in rows
    ]


def get_agent_or_404(db: Session, agent_id: uuid.UUID) -> models.User:
    # Only role='agent' users can be managed here — admins can't be edited/deleted.
    agent = (
        db.query(models.User)
        .filter(models.User.id == str(agent_id), models.User.role == "agent")
        .first()
    )
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@router.put("/admin/agents/{agent_id}", response_model=AgentOut)
def update_agent(
    agent_id: uuid.UUID,
    data: AgentUpdate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    agent = get_agent_or_404(db, agent_id)

    # Blank/omitted password means "leave it unchanged"; only a new one is checked.
    if data.password and len(data.password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Password must be at least {MIN_PASSWORD_LENGTH} characters",
        )

    # The new email must not belong to a DIFFERENT user.
    email = data.email.lower()
    clash = (
        db.query(models.User)
        .filter(models.User.email == email, models.User.id != agent.id)
        .first()
    )
    if clash:
        raise HTTPException(status_code=400, detail="A user with this email already exists")

    agent.name = data.name
    agent.email = email
    if data.password:
        agent.password_hash = hash_password(data.password)
    if data.is_active is not None:
        agent.is_active = data.is_active
    db.commit()
    db.refresh(agent)

    call_count = db.query(func.count(models.Call.id)).filter(models.Call.user_id == agent.id).scalar()
    return AgentOut.model_validate(agent).model_copy(update={"call_count": call_count})


@router.post("/admin/agents/{agent_id}/regenerate-code", response_model=AgentOut)
def regenerate_connect_code(
    agent_id: uuid.UUID,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    """Issue a fresh connect code, invalidating the old one.

    Use when a code leaks or a phone is lost. Already-issued tokens are NOT
    affected — disable the agent for that (is_active=False).
    """
    agent = get_agent_or_404(db, agent_id)
    agent.connect_code = connect_code.unique_code(db)
    db.commit()
    db.refresh(agent)

    call_count = db.query(func.count(models.Call.id)).filter(models.Call.user_id == agent.id).scalar()
    return AgentOut.model_validate(agent).model_copy(update={"call_count": call_count})


@router.delete("/admin/agents/{agent_id}")
def delete_agent(
    agent_id: uuid.UUID,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    agent = get_agent_or_404(db, agent_id)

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
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete: this agent has {call_count} calls. Disable them instead.",
        )

    # Zero calls: remove their device rows, then the agent. No calls/recordings touched.
    db.query(models.Device).filter(models.Device.user_id == agent.id).delete(synchronize_session=False)
    db.query(models.User).filter(models.User.id == agent.id).delete(synchronize_session=False)
    db.commit()
    return {"deleted": str(agent_id)}
