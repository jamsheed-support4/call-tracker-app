from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_current_user, get_db, require_admin
from app.core.constants import whatsapp_client_call_id
from app.schemas.recordings import PendingRecordingOut
from app.services import device_service, recording_service
from app.services.errors import Forbidden, NotFound, ServiceError, TooLarge, Unavailable, ValidationFailed

router = APIRouter()

_STATUS = {ValidationFailed: 422, NotFound: 404, Forbidden: 403, Unavailable: 503, TooLarge: 413}


@router.post(
    "/recordings/upload",
    responses={413: {"description": "Recording over MAX_UPLOAD_BYTES; the call is marked too_large"}},
)
def upload_recording(
    device_id: str = Form(...),
    client_call_id: Optional[str] = Form(None),
    client_key: Optional[str] = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    """Attach audio to a call already synced from this device, found by
    client_call_id (phone calls, and every old app version) or by client_key
    (WhatsApp calls; client_key wins if both are sent). The call may have been
    synced any time before: a WhatsApp call synced from its notification gets
    its Cube recording later this way."""
    # WhatsApp audio is trimmed to the call (0 s .. duration + 30 s) before it is
    # stored; an unanswered call's file is ignored and a Cube-only call's is
    # withheld (see recording_service). Kept out of the docstring above, which
    # is the public OpenAPI description.
    if client_key and client_key.strip():
        client_call_id = whatsapp_client_call_id(client_key.strip())
    if not client_call_id:
        raise HTTPException(status_code=422, detail="client_call_id or client_key is required")
    # A plain `def`, so FastAPI runs it in a worker thread: the service's
    # ffmpeg conversion can't block the event loop.
    try:
        result = recording_service.upload_recording(
            db, user.id, device_id, client_call_id,
            file.file, file.filename, file.content_type,
        )
    except TooLarge as e:
        device_service.mark_seen(db, user)  # the phone is alive, the file just too big
        raise HTTPException(status_code=413, detail=e.message) from e
    except ServiceError as e:
        raise HTTPException(status_code=_STATUS[type(e)], detail=e.message) from e
    device_service.mark_seen(db, user)  # an upload counts as "last seen", like a heartbeat
    # WhatsApp files that are never stored still get a 200 (the phone must
    # stop retrying): status "withheld" (Cube-only call, no confirmed call) or
    # "not_needed" (unanswered call), size_bytes 0.
    return {"status": result.status, "size_bytes": result.size_bytes}


# Retry list for the app: calls on this user's active device that should have
# audio but don't yet. The user comes from the token (never from the query),
# same as /calls/batch.
@router.get("/recordings/pending", response_model=list[PendingRecordingOut])
def pending_recordings(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return recording_service.pending_recordings(db, user.id)


@router.get("/admin/calls/{call_id}/recording")
def get_recording(
    call_id: str,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    # Streamed from storage in chunks, never loaded whole. No Range support: the
    # dashboard fetches the whole file into a blob and seeks in the browser.
    try:
        stream = recording_service.open_recording_stream(db, call_id)
    except ServiceError as e:
        raise HTTPException(status_code=_STATUS[type(e)], detail=e.message) from e
    return StreamingResponse(
        stream.chunks(),
        media_type=stream.content_type,
        headers={"Content-Length": str(stream.size)},
        # chunks() closes the stored file when it finishes or fails; this covers
        # a stream that never started. (On a client disconnect the abandoned
        # generator's cleanup closes it when it is garbage-collected.)
        background=BackgroundTask(stream.close),
    )
