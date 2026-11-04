"""Recordings: the phone uploading a call's audio (/recordings/upload), the
phone asking which calls still need audio (/recordings/pending), and reading a
call's audio back (/admin/calls/{id}/recording, and later a transcription worker).

Takes a DB session and plain values (audio as bytes or a file-like object),
never FastAPI types. Talks to storage only through app.storage.get_storage().
Failures are raised as app.services.errors exceptions; the routes map them to HTTP.
"""
import io
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import BinaryIO, Optional, Union

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app import models
from app.core.constants import is_no_recording_direction_sql
from app.services import audio_convert
from app.services.errors import Forbidden, NotFound, Unavailable
from app.services.validation import canonical_uuid
from app import storage

CALL_NOT_FOUND = "Call not found"
CALL_NOT_YOURS = "This call belongs to another user"
NO_RECORDING = "No recording"
FILE_MISSING = "File missing"
STORAGE_UNAVAILABLE = "Recording storage unavailable, try again later"


# ---------- upload from the phone ----------

@dataclass
class UploadResult:
    storage_key: str
    size_bytes: int
    content_type: str


def upload_recording(
    db: Session,
    user_id: str,
    device_id: str,
    client_call_id: str,
    audio: Union[bytes, BinaryIO],
    filename: Optional[str],
    content_type: Optional[str],
) -> UploadResult:
    """Store the audio for one of the user's calls and mark the call uploaded.

    `audio` is the file's bytes or a readable file object (read only after the
    call is found and found to be the user's). `filename` and `content_type`
    are what the client declared. Re-uploading replaces the stored recording;
    if the new file has a different key (another extension), the old file is
    deleted once the database points at the new one.
    Raises ValidationFailed (bad device_id), NotFound, Forbidden.
    """
    device_id = canonical_uuid(device_id, "device_id")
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
        raise NotFound(CALL_NOT_FOUND)
    # Only the agent the call is attributed to may attach (or replace) its audio.
    if call.user_id != user_id:
        raise Forbidden(CALL_NOT_YOURS)

    # Save the audio file to storage, named by call id.
    # AMR/3GP recordings get transcoded to M4A first — browsers can't play them,
    # so the dashboard player would be dead for anything a recorder app like
    # Cube ACR produced. Every other format is stored exactly as it arrived.
    # Synchronous on purpose: the upload route is a plain `def`, so FastAPI runs
    # it in a worker thread and the ffmpeg call can't block the event loop.
    ext = audio_convert.extension_of(filename) or ".m4a"
    contents = audio.read() if hasattr(audio, "read") else audio
    stored_type = content_type or audio_convert.content_type_for(ext)

    if audio_convert.needs_conversion(filename, content_type):
        try:
            contents = audio_convert.to_m4a(contents, ext)
            ext = audio_convert.TARGET_EXTENSION
            stored_type = audio_convert.TARGET_CONTENT_TYPE
        except Exception:
            # Never lose a recording: keep the original so it can still be
            # downloaded, even though the browser player won't handle it. Name
            # and type it as what it really is (AMR/3GP), not as the M4A it
            # would have become.
            logging.exception("Recording conversion failed for call %s; storing original", call.id)
            ext, stored_type = audio_convert.original_format(filename, content_type)

    stored_name = f"{call.id}{ext}"
    store = storage.get_storage()
    store.put(stored_name, io.BytesIO(contents), stored_type)

    # Record it in the DB (or update if it already exists).
    existing = db.query(models.Recording).filter(models.Recording.call_id == call.id).first()
    old_key = existing.storage_key if existing else None
    if existing:
        existing.storage_key = stored_name
        existing.size_bytes = len(contents)
        existing.mime_type = stored_type
    else:
        db.add(models.Recording(
            call_id=call.id,
            storage_key=stored_name,
            size_bytes=len(contents),
            mime_type=stored_type,
        ))
    call.recording_status = "uploaded"
    db.commit()

    # Only now that the DB points at the new file is the old one unused.
    # A failed delete leaves an orphan file, not a broken recording: log it
    # and still report success.
    if old_key and old_key != stored_name:
        try:
            store.delete(old_key)
        except Exception:
            logging.exception("Could not delete replaced recording %s from storage", old_key)

    return UploadResult(storage_key=stored_name, size_bytes=len(contents), content_type=stored_type)


# ---------- retry list for the phone ----------

# This user's calls that should have audio but don't yet. Read-only.
PENDING_RECORDINGS_WINDOW = timedelta(days=7)
PENDING_RECORDINGS_MAX = 500


def pending_recordings(
    db: Session, user_id: str, now: Optional[datetime] = None,
) -> list[models.Call]:
    """The user's recent talk-time calls with no stored audio, newest first.

    Only calls from the last PENDING_RECORDINGS_WINDOW, at most
    PENDING_RECORDINGS_MAX of them. `now` is for tests; defaults to the clock.
    """
    since = (now or datetime.now(timezone.utc)) - PENDING_RECORDINGS_WINDOW
    return (
        db.query(models.Call)
        .filter(
            models.Call.user_id == user_id,
            models.Call.duration_sec > 0,
            # Missed/rejected/blocked never have audio, whatever duration was stored.
            ~is_no_recording_direction_sql(models.Call.direction),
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


# ---------- reading audio back ----------

@dataclass
class RecordingAudio:
    data: bytes
    content_type: str  # what the bytes are, for a player or a transcriber
    format: str        # the stored file's extension without the dot ("m4a"); "" if none
    filename: str      # the storage key


def get_recording_audio(db: Session, call_id: str) -> RecordingAudio:
    """The stored audio for a call, read from storage.

    Raises ValidationFailed (bad call_id), NotFound(NO_RECORDING) when the call
    has no recording row, NotFound(FILE_MISSING) when storage has no such file,
    Unavailable(STORAGE_UNAVAILABLE) when storage fails any other way (logged).
    """
    call_id = canonical_uuid(call_id, "call_id")
    rec = db.query(models.Recording).filter(models.Recording.call_id == call_id).first()
    if not rec:
        raise NotFound(NO_RECORDING)
    try:
        data = storage.get_storage().get(rec.storage_key).data
    except storage.FileNotFound:
        raise NotFound(FILE_MISSING) from None
    except Exception:
        logging.exception("Could not read recording %s from storage", rec.storage_key)
        raise Unavailable(STORAGE_UNAVAILABLE)
    return RecordingAudio(
        data=data,
        # The type recorded at upload; the key's extension only when that is unusable.
        content_type=audio_convert.playback_content_type(rec.storage_key, rec.mime_type),
        format=audio_convert.extension_of(rec.storage_key).lstrip("."),
        filename=rec.storage_key,
    )
