import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db, require_admin
from app.schemas.agents import AgentIn, AgentOut, AgentUpdate
from app.services import agent_service
from app.services.errors import Conflict, NotFound, ServiceError, ValidationFailed

router = APIRouter()

# Status code per service error. Conflict is 400, not 409: these endpoints
# have always answered 400 for a taken email or an agent that has calls.
_STATUS = {NotFound: 404, ValidationFailed: 400, Conflict: 400}


def _http_error(e: ServiceError) -> HTTPException:
    return HTTPException(status_code=_STATUS[type(e)], detail=e.message)


def _agent_out(agent: models.User, call_count: int) -> AgentOut:
    return AgentOut.model_validate(agent).model_copy(update={"call_count": call_count})


@router.post("/admin/agents", response_model=AgentOut)
def create_agent(
    agent: AgentIn,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    try:
        created_agent = agent_service.create_agent(
            db,
            agent.name,
            agent.email,
            agent.password,
            employee_code=agent.employee_code,
        )
        return _agent_out(
            created_agent,
            agent_service.call_count(db, created_agent),
        )
    except ServiceError as e:
        raise _http_error(e) from e


@router.get("/admin/agents", response_model=list[AgentOut])
def list_agents(
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    return [_agent_out(u, n) for u, n in agent_service.list_agents(db)]


@router.put("/admin/agents/{agent_id}", response_model=AgentOut)
def update_agent(
    agent_id: uuid.UUID,
    data: AgentUpdate,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    try:
        agent, call_count = agent_service.update_agent(
            db,
            agent_id,
            name=data.name,
            email=data.email,
            password=data.password,
            is_active=data.is_active,
            employee_code=data.employee_code,
            # Sent (even as null) = change it; missing = keep the current code.
            update_employee_code="employee_code" in data.model_fields_set,
        )
    except ServiceError as e:
        raise _http_error(e) from e

    return _agent_out(agent, call_count)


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
    try:
        agent, call_count = agent_service.regenerate_connect_code(db, agent_id)
    except ServiceError as e:
        raise _http_error(e) from e

    return _agent_out(agent, call_count)


@router.delete("/admin/agents/{agent_id}")
def delete_agent(
    agent_id: uuid.UUID,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    try:
        agent_service.delete_agent(db, agent_id)
    except ServiceError as e:
        raise _http_error(e) from e

    return {"deleted": str(agent_id)}
