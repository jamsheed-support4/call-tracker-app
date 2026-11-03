import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_current_user, get_db, require_admin, require_uuid
from app.core.constants import NO_RECORDING_DIRECTIONS
from app.schemas.recordings import PendingRecordingOut
from app.services import audio_convert
from app.storage import storage

router = APIRouter()


@router.post("/recordings/upload")
def upload_recording(
    device_id: str = Form(...),
    client_call_id: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    device_id = require_uuid(device_id, "device_id")
    # Find the call this recording belongs to.
    call = (
        db.query(models.Call)
        .filter(
            models.Call.device_id == device_id,
            models.Call.client_call_id == client_call_id,
        )
        .first()
    )
    if not call:
        raise HTTPException(status_code=404, detail="Call not found")
    # Only the agent the call is attributed to may attach (or replace) its audio.
    if call.user_id != user.id:
        raise HTTPException(status_code=403, detail="This call belongs to another user")

    # Save the audio file to cloud storage (Supabase), named by call id.
    # AMR/3GP recordings get transcoded to M4A first — browsers can't play them,
    # so the dashboard player would be dead for anything a recorder app like
    # Cube ACR produced. Every other format is stored exactly as it arrived.
    # This handler is a plain `def`, so FastAPI already runs it in a worker
    # thread: the ffmpeg call can't block the event loop.
    ext = audio_convert.extension_of(file.filename) or ".m4a"
    contents = file.file.read()
    content_type = file.content_type or audio_convert.content_type_for(ext)

    if audio_convert.needs_conversion(file.filename, file.content_type):
        try:
            contents = audio_convert.to_m4a(contents, ext)
            ext = audio_convert.TARGET_EXTENSION
            content_type = audio_convert.TARGET_CONTENT_TYPE
        except Exception:
            # Never lose a recording: keep the original so it can still be
            # downloaded, even though the browser player won't handle it.
            logging.exception("Recording conversion failed for call %s; storing original", call.id)

    stored_name = f"{call.id}{ext}"
    storage.upload_file(stored_name, contents, content_type)

    # Record it in the DB (or update if it already exists).
    existing = db.query(models.Recording).filter(models.Recording.call_id == call.id).first()
    if existing:
        existing.storage_key = stored_name
        existing.size_bytes = len(contents)
        existing.mime_type = content_type
    else:
        db.add(models.Recording(
            call_id=call.id,
            storage_key=stored_name,
            size_bytes=len(contents),
            mime_type=content_type,
        ))
    call.recording_status = "uploaded"
    db.commit()

    return {"status": "uploaded", "size_bytes": len(contents)}


# Retry list for the app: this user's calls that should have audio but don't yet.
# Read-only. The user comes from the token (never from the query), same as /calls/batch.
PENDING_RECORDINGS_WINDOW = timedelta(days=7)
PENDING_RECORDINGS_MAX = 500


@router.get("/recordings/pending", response_model=list[PendingRecordingOut])
def pending_recordings(
    db: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    since = datetime.now(timezone.utc) - PENDING_RECORDINGS_WINDOW
    return (
        db.query(models.Call)
        .filter(
            models.Call.user_id == user.id,
            models.Call.duration_sec > 0,
            # Missed/rejected/blocked never have audio, whatever duration was stored.
            ~func.lower(func.trim(models.Call.direction)).in_(NO_RECORDING_DIRECTIONS),
            or_(
                models.Call.recording_status.is_(None),
                models.Call.recording_status.notin_(("uploaded", "not_needed")),
            ),
            models.Call.started_at >= since,
        )
        .order_by(models.Call.started_at.desc())
        .limit(PENDING_RECORDINGS_MAX)
        .all()
    )


@router.get("/admin/calls/{call_id}/recording")
def get_recording(
    call_id: str,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    call_id = require_uuid(call_id, "call_id")
    rec = db.query(models.Recording).filter(models.Recording.call_id == call_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="No recording")
    try:
        data = storage.download_file(rec.storage_key)
    except Exception:
        raise HTTPException(status_code=404, detail="File missing")
    # The stored key's extension is the truth about what the bytes are; a row's
    # mime_type may predate conversion or have come from a sloppy client.
    return Response(
        content=data,
        media_type=audio_convert.content_type_for(rec.storage_key, rec.mime_type),
    )
