
"""Read-only integration API for the CRM and WorkPulse."""

from dataclasses import replace
from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app import models
from app.api.deps import get_db, require_integration_key, require_integration_scope
from app.core import config
from app.core.config import SCOPE_AGENTS, SCOPE_CALLS, SCOPE_RECORDINGS
from app.schemas.integrations import (
    IntegrationAgentOut, IntegrationCallOut, IntegrationCallPage, RecordingUrlOut,
)
from app.services import integration_service, recording_service
from app.services.errors import (
    NotFound, ServiceError, Unauthorized, Unavailable, ValidationFailed,
)

router = APIRouter(
    prefix="/integrations",
    tags=["integrations"],
    dependencies=[Depends(require_integration_key)],
)

playback_router = APIRouter(prefix="/integrations", tags=["integrations"])

_STATUS = {
    ValidationFailed: 422,
    NotFound: 404,
    Unavailable: 503,
    Unauthorized: 401,
}

CallType = Literal["incoming", "outgoing", "missed", "rejected", "unknown"]
Channel = Literal["phone", "whatsapp"]


def _http_error(e: ServiceError) -> HTTPException:
    return HTTPException(status_code=_STATUS.get(type(e), 500), detail=e.message)


def _workpulse_agent_ids(db: Session) -> list[str]:
    """Only agents mapped to WorkPulse."""
    ids = (
        db.query(models.User.id)
        .filter(
            models.User.role == "agent",
            models.User.workpulse_employee_id.isnot(None),
        )
        .all()
    )
    return [str(row[0]) for row in ids]


@router.get("/agents", response_model=list[IntegrationAgentOut])
def list_agents(
    employee_code: Optional[str] = Query(
        default=None,
        description="Only the agent with this employee code, in any case",
    ),
    client: str = Depends(require_integration_scope(SCOPE_AGENTS)),
    db: Session = Depends(get_db),
):
    try:
        agents = integration_service.list_agents(db, employee_code=employee_code)

        if client == config.INTEGRATION_WORKPULSE:
            agents = [u for u in agents if u.workpulse_employee_id is not None]

    except ServiceError as e:
        raise _http_error(e) from e

    return [IntegrationAgentOut.from_user(u) for u in agents]


@router.get("/calls", response_model=IntegrationCallPage)
def list_calls(
    agent_ids: Optional[str] = Query(default=None, description="Comma-separated agent ids"),
    phones: Optional[str] = Query(default=None, description="Comma-separated numbers, any format"),
    date_from: Optional[date] = Query(default=None, description="YYYY-MM-DD, inclusive, India time"),
    date_to: Optional[date] = Query(default=None, description="YYYY-MM-DD, inclusive, India time"),
    call_type: Optional[CallType] = None,
    channel: Optional[Channel] = Query(default=None, description="phone or whatsapp; both when omitted"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(
        default=integration_service.DEFAULT_PAGE_SIZE,
        ge=1,
        le=integration_service.MAX_PAGE_SIZE,
    ),
    client: str = Depends(require_integration_scope(SCOPE_CALLS)),
    db: Session = Depends(get_db),
):
    try:
        query = integration_service.CallQuery.from_params(
            agent_ids, phones, date_from, date_to, call_type, channel
        )

        if client == config.INTEGRATION_WORKPULSE:
            allowed_ids = _workpulse_agent_ids(db)

            if query.agent_ids is not None:
                allowed_set = set(allowed_ids)
                allowed_ids = [agent_id for agent_id in query.agent_ids if agent_id in allowed_set]

            query = replace(query, agent_ids=allowed_ids)

        rows, total = integration_service.list_calls(
            db, query, page=page, page_size=page_size
        )

    except ServiceError as e:
        raise _http_error(e) from e

    return IntegrationCallPage(
        items=[IntegrationCallOut.from_call(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/calls/{call_id}", response_model=IntegrationCallOut)
def get_call(
    call_id: str,
    client: str = Depends(require_integration_scope(SCOPE_CALLS)),
    db: Session = Depends(get_db),
):
    try:
        result = integration_service.get_call(db, call_id)

        if (
            client == config.INTEGRATION_WORKPULSE
            and (
                result.call.user is None
                or result.call.user.workpulse_employee_id is None
            )
        ):
            raise NotFound(integration_service.CALL_NOT_FOUND)

        return IntegrationCallOut.from_call(result)

    except ServiceError as e:
        raise _http_error(e) from e


@router.get("/calls/{call_id}/recording-url", response_model=RecordingUrlOut)
def recording_url(
    call_id: str,
    request: Request,
    client: str = Depends(require_integration_scope(SCOPE_RECORDINGS)),
    db: Session = Depends(get_db),
):
    try:
        if client == config.INTEGRATION_WORKPULSE:
            result = integration_service.get_call(db, call_id)
            if (
                result.call.user is None
                or result.call.user.workpulse_employee_id is None
            ):
                raise NotFound(integration_service.CALL_NOT_FOUND)

        link = integration_service.recording_link(db, call_id)
        url = link.url

        if url is None:
            token = integration_service.recording_token(
                link.call_id, client=client
            )
            url = str(
                request.url_for("play_recording", call_id=link.call_id)
                .include_query_params(token=token)
            )

    except ServiceError as e:
        raise _http_error(e) from e

    return RecordingUrlOut(
        url=url,
        expires_in=integration_service.RECORDING_URL_TTL,
        content_type=link.content_type,
    )


@playback_router.get("/recordings/{call_id}", name="play_recording")
def play_recording(
    call_id: str,
    token: Optional[str] = None,
    db: Session = Depends(get_db),
):
    try:
        call_id = integration_service.check_recording_token(call_id, token)
        stream = recording_service.open_recording_stream(db, call_id)

    except ServiceError as e:
        raise _http_error(e) from e

    return StreamingResponse(
        stream.chunks(),
        media_type=stream.content_type,
        headers={"Content-Length": str(stream.size)},
        background=BackgroundTask(stream.close),
    )
