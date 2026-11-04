from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_current_user, get_db, require_admin
from app.schemas.recordings import PendingRecordingOut
from app.services import recording_service
from app.services.errors import Forbidden, NotFound, ServiceError, Unavailable, ValidationFailed

router = APIRouter()

_STATUS = {ValidationFailed: 422, NotFound: 404, Forbidden: 403, Unavailable: 503}


@router.post("/recordings/upload")
def upload_recording(
    device_id: str = Form(...),
    client_call_id: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    # A plain `def`, so FastAPI runs it in a worker thread: the service's
    # ffmpeg conversion can't block the event loop.
    try:
        result = recording_service.upload_recording(
            db, user.id, device_id, client_call_id,
            file.file, file.filename, file.content_type,
        )
    except ServiceError as e:
        raise HTTPException(status_code=_STATUS[type(e)], detail=e.message) from e
    return {"status": "uploaded", "size_bytes": result.size_bytes}


# Retry list for the app: this user's calls that should have audio but don't yet.
# The user comes from the token (never from the query), same as /calls/batch.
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
    try:
        audio = recording_service.get_recording_audio(db, call_id)
    except ServiceError as e:
        raise HTTPException(status_code=_STATUS[type(e)], detail=e.message) from e
    return Response(content=audio.data, media_type=audio.content_type)
