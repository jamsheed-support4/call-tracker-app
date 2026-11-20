"""Recordings: the phone uploading a call's audio (/recordings/upload), the
phone asking which calls still need audio (/recordings/pending), and reading a
call's audio back (/admin/calls/{id}/recording, and later a transcription worker).

Takes a DB session and plain values (audio as bytes or a file-like object),
never FastAPI types. Talks to storage only through app.storage.get_storage().
Failures are raised as app.services.errors exceptions; the routes map them to HTTP.

Audio is streamed, never held whole in memory: uploads go to storage straight
from the file object, AMR conversion works through temp files, and playback and
the temp-file download read from storage in chunks.
"""
import io
import logging
import os
import shutil
import tempfile
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import BinaryIO, Callable, Iterator, Optional, Union

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import models
from app.core import config
from app.core.constants import RECORDING_NOT_WANTED_STATUSES, WHATSAPP_CLIENT_CALL_ID_PREFIX, wants_recording_sql
from app.services import audio_convert, device_service, whatsapp_merge
from app.services.errors import Forbidden, NotFound, TooLarge, Unavailable
from app.services.validation import canonical_uuid
from app import storage

CALL_NOT_FOUND = "Call not found"
CALL_NOT_YOURS = "This call belongs to another user"
NO_RECORDING = "No recording"
FILE_MISSING = "File missing"
STORAGE_UNAVAILABLE = "Recording storage unavailable, try again later"

# Status of a call whose upload was over the size limit. Not asked for again
# (see RECORDING_NOT_WANTED_STATUSES); a later upload under the limit still wins.
TOO_LARGE_STATUS = "too_large"

CHUNK_BYTES = 1024 * 1024  # read/write size when streaming audio


def max_upload_bytes() -> int:
    """MAX_UPLOAD_BYTES (read on every call, so tests can change it)."""
    return config.upload_settings.max_upload_bytes


def too_large_message(limit: int) -> str:
    """'Recording too large (max 50 MB)' for a 50,000,000-byte limit."""
    return f"Recording too large (max {limit / 1_000_000:g} MB)"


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

    `audio` is the file's bytes or a readable file object (touched only after
    the call is found and found to be the user's). `filename` and `content_type`
    are what the client declared. Re-uploading replaces the stored recording;
    if the new file has a different key (another extension), the old file is
    deleted once the database points at the new one.

    Over MAX_UPLOAD_BYTES (as uploaded, or after AMR conversion): nothing is
    stored, the call is marked too_large (unless it already has a recording)
    and TooLarge is raised.
    A storage failure while saving is logged and raised as
    Unavailable(STORAGE_UNAVAILABLE); the call keeps its status.
    Raises ValidationFailed (bad device_id), NotFound, Forbidden, TooLarge, Unavailable.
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
    if not call and client_call_id.startswith(WHATSAPP_CLIENT_CALL_ID_PREFIX):
        # A Cube-only call merged into its notification call: the phone still
        # uploads under the Cube call's key (whatsapp_merge).
        call = whatsapp_merge.resolve_alias(
            db, device_id, client_call_id[len(WHATSAPP_CLIENT_CALL_ID_PREFIX):])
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
    limit = max_upload_bytes()
    ext = audio_convert.extension_of(filename) or ".m4a"
    stored_type = content_type or audio_convert.content_type_for(ext)
    store = storage.get_storage()

    # Every temp file (spooled upload, conversion output) is closed and
    # deleted when this block exits, however it exits.
    with ExitStack() as cleanup:
        source, size = _sized_upload(audio, limit, cleanup)
        if size > limit:
            _reject_too_large(db, call, limit, f"over {limit} bytes uploaded")

        if audio_convert.needs_conversion(filename, content_type):
            start = source.tell()
            try:
                converted = cleanup.enter_context(audio_convert.converted_to_m4a(source, ext))
            except Exception:
                # Never lose a recording: keep the original so it can still be
                # downloaded, even though the browser player won't handle it. Name
                # and type it as what it really is (AMR/3GP), not as the M4A it
                # would have become.
                logging.exception("Recording conversion failed for call %s; storing original", call.id)
                ext, stored_type = audio_convert.original_format(filename, content_type)
                source.seek(start)
            else:
                size = os.path.getsize(converted)
                if size > limit:
                    _reject_too_large(db, call, limit, f"{size} bytes after conversion")
                source = cleanup.enter_context(open(converted, "rb"))
                ext = audio_convert.TARGET_EXTENSION
                stored_type = audio_convert.TARGET_CONTENT_TYPE

        stored_name = f"{call.id}{ext}"
        try:
            store.put(stored_name, source, stored_type)
        except Exception:
            # The call stays as it was (still wanted), so the phone retries later.
            logging.exception("Could not store recording %s", stored_name)
            raise Unavailable(STORAGE_UNAVAILABLE)

    # Record it in the DB (or update if it already exists).
    existing = db.query(models.Recording).filter(models.Recording.call_id == call.id).first()
    old_key = existing.storage_key if existing else None
    if existing:
        existing.storage_key = stored_name
        existing.size_bytes = size
        existing.mime_type = stored_type
    else:
        db.add(models.Recording(
            call_id=call.id,
            storage_key=stored_name,
            size_bytes=size,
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

    return UploadResult(storage_key=stored_name, size_bytes=size, content_type=stored_type)


def _sized_upload(
    audio: Union[bytes, BinaryIO], limit: int, cleanup: ExitStack,
) -> tuple[BinaryIO, int]:
    """The upload as a seekable file positioned at its start, and its size.

    A seekable file (what FastAPI hands over: the upload already spooled to a
    temp file) is measured by seeking, without reading it. Anything else is
    copied in chunks into a temp file, stopping as soon as it passes `limit`;
    the size returned is then only known to be over the limit.
    """
    if isinstance(audio, (bytes, bytearray)):
        return io.BytesIO(audio), len(audio)
    try:
        start = audio.tell()
        end = audio.seek(0, os.SEEK_END)
        audio.seek(start)
        return audio, end - start
    except (AttributeError, OSError, ValueError):  # io.UnsupportedOperation is both
        pass
    spool = cleanup.enter_context(tempfile.TemporaryFile(prefix="rec-upload-"))
    size = 0
    while chunk := audio.read(CHUNK_BYTES):
        size += len(chunk)
        if size > limit:
            break
        spool.write(chunk)
    spool.seek(0)
    return spool, size


def _reject_too_large(db: Session, call: models.Call, limit: int, detail: str) -> None:
    """Mark the call too_large (so the phone stops retrying) and raise TooLarge.

    Nothing is stored. A call that already has a stored recording keeps it and
    its "uploaded" status: only the oversized replacement is refused.
    """
    has_recording = db.query(models.Recording.id).filter(
        models.Recording.call_id == call.id).first() is not None
    logging.warning("Recording for call %s rejected: %s (limit %d)%s", call.id, detail, limit,
                    "; earlier recording kept" if has_recording else "")
    if not has_recording:
        call.recording_status = TOO_LARGE_STATUS
        db.commit()
    raise TooLarge(too_large_message(limit))


# ---------- retry list for the phone ----------

# This user's calls that should have audio but don't yet. Read-only.
PENDING_RECORDINGS_WINDOW = timedelta(days=7)
PENDING_RECORDINGS_MAX = 500


def pending_recordings(
    db: Session, user_id: str, now: Optional[datetime] = None,
) -> list[models.Call]:
    """Recent talk-time calls with no stored audio on the user's active device
    that can have audio (incoming/outgoing, and Cube-only WhatsApp calls),
    newest first.

    Only the active device: the phone uploads with its own device_id, so a call
    on a replaced device row could never be matched (the upload would 404 on
    every retry).

    Only calls from the last PENDING_RECORDINGS_WINDOW, at most
    PENDING_RECORDINGS_MAX of them. Calls marked too_large are left out, so the
    phone stops re-sending a file that will be refused again.
    `now` is for tests; defaults to the clock.
    """
    since = (now or datetime.now(timezone.utc)) - PENDING_RECORDINGS_WINDOW
    return (
        db.query(models.Call)
        .filter(
            models.Call.user_id == user_id,
            models.Call.device_id.in_(
                select(models.Device.id).where(device_service.active_device_filter(user_id))),
            models.Call.duration_sec > 0,
            # Only calls that can have audio, whatever duration was stored
            # (also covers rows stored "pending" before that rule).
            wants_recording_sql(models.Call),
            or_(
                models.Call.recording_status.is_(None),
                models.Call.recording_status.notin_(RECORDING_NOT_WANTED_STATUSES),
            ),
            models.Call.started_at >= since,
        )
        .order_by(models.Call.started_at.desc())
        .limit(PENDING_RECORDINGS_MAX)
        .all()
    )


# ---------- reading audio back ----------

def _recording_row(db: Session, call_id: str) -> models.Recording:
    """Raises ValidationFailed (bad call_id) or NotFound(NO_RECORDING)."""
    call_id = canonical_uuid(call_id, "call_id")
    rec = db.query(models.Recording).filter(models.Recording.call_id == call_id).first()
    if not rec:
        raise NotFound(NO_RECORDING)
    return rec


def _read_storage(key: str, action: Callable):
    """Run a storage read, turning a missing file into NotFound(FILE_MISSING)
    and any other failure into Unavailable(STORAGE_UNAVAILABLE) (logged)."""
    try:
        return action()
    except storage.FileNotFound:
        raise NotFound(FILE_MISSING) from None
    except Exception:
        logging.exception("Could not read recording %s from storage", key)
        raise Unavailable(STORAGE_UNAVAILABLE)


def _playback_type(rec: models.Recording) -> str:
    # The type recorded at upload; the key's extension only when that is unusable.
    return audio_convert.playback_content_type(rec.storage_key, rec.mime_type)


def _format_of(key: str) -> str:
    return audio_convert.extension_of(key).lstrip(".")


@dataclass
class RecordingAudio:
    data: bytes
    content_type: str  # what the bytes are, for a player or a transcriber
    format: str        # the stored file's extension without the dot ("m4a"); "" if none
    filename: str      # the storage key


def get_recording_audio(db: Session, call_id: str) -> RecordingAudio:
    """The stored audio for a call, read into memory. Fine for short
    recordings; prefer download_recording_to_tempfile for long ones.

    Raises ValidationFailed (bad call_id), NotFound(NO_RECORDING) when the call
    has no recording row, NotFound(FILE_MISSING) when storage has no such file,
    Unavailable(STORAGE_UNAVAILABLE) when storage fails any other way (logged).
    """
    rec = _recording_row(db, call_id)
    data = _read_storage(rec.storage_key, lambda: storage.get_storage().get(rec.storage_key).data)
    return RecordingAudio(
        data=data,
        content_type=_playback_type(rec),
        format=_format_of(rec.storage_key),
        filename=rec.storage_key,
    )


class RecordingStream:
    """A call's stored audio, open for streaming. Iterate chunks() once; it
    closes the stored file when it ends. close() is safe to call again."""

    def __init__(self, body: BinaryIO, size: int, content_type: str, filename: str):
        self._body = body
        self.size = size                  # bytes, for Content-Length
        self.content_type = content_type  # same as get_recording_audio's
        self.filename = filename          # the storage key

    def chunks(self, chunk_bytes: int = CHUNK_BYTES) -> Iterator[bytes]:
        try:
            while chunk := self._body.read(chunk_bytes):
                yield chunk
        except Exception:
            # Headers are already sent, so the client just sees a cut-off body.
            logging.exception("Streaming recording %s from storage failed", self.filename)
            raise
        finally:
            self.close()

    def close(self) -> None:
        self._body.close()


def open_recording_stream(db: Session, call_id: str) -> RecordingStream:
    """The stored audio for a call, opened to stream in chunks (dashboard
    playback). Raises like get_recording_audio, before anything is streamed."""
    rec = _recording_row(db, call_id)
    stored = _read_storage(rec.storage_key, lambda: storage.get_storage().open(rec.storage_key))
    return RecordingStream(stored.body, stored.size, _playback_type(rec), rec.storage_key)


@dataclass
class DownloadedRecording:
    path: str          # temp file holding the audio; deleted when the `with` ends
    size_bytes: int
    content_type: str  # same as RecordingAudio's
    format: str
    filename: str      # the storage key


@contextmanager
def download_recording_to_tempfile(db: Session, call_id: str) -> Iterator[DownloadedRecording]:
    """Stream a call's stored audio into a temp file, for long recordings
    (e.g. the transcription worker). The file ends in the recording's own
    extension, so tools like ffmpeg can tell the format:

        with download_recording_to_tempfile(db, call_id) as rec:
            transcribe(rec.path)

    The file is deleted when the block exits, normally or by an exception.
    Raises like get_recording_audio; a read that breaks off part-way is
    Unavailable too, and leaves no file behind.
    """
    rec = _recording_row(db, call_id)
    key = rec.storage_key
    stored = _read_storage(key, lambda: storage.get_storage().open(key))
    path = None
    try:
        fd, path = tempfile.mkstemp(prefix="rec-download-", suffix=audio_convert.extension_of(key))
        with os.fdopen(fd, "wb") as out:
            _read_storage(key, lambda: shutil.copyfileobj(stored.body, out, CHUNK_BYTES))
        stored.body.close()
        yield DownloadedRecording(
            path=path,
            size_bytes=os.path.getsize(path),
            content_type=_playback_type(rec),
            format=_format_of(key),
            filename=key,
        )
    finally:
        stored.body.close()
        if path is not None:
            try:
                os.remove(path)
            except OSError:
                pass


# ---------- short-lived links (integration API) ----------

@dataclass
class RecordingLink:
    url: Optional[str]  # presigned storage URL; None when the backend can't presign
    content_type: str   # same as get_recording_audio's
    filename: str       # the storage key


def recording_link(db: Session, call_id: str, expires_in: int) -> RecordingLink:
    """A URL a browser can fetch the call's stored audio from, valid for
    `expires_in` seconds. url is None when the storage backend can't presign
    (e.g. local): the caller then hands out its own signed link instead.

    Raises like get_recording_audio: NotFound(NO_RECORDING) without a
    recording row, NotFound(FILE_MISSING) when storage has no such file,
    Unavailable(STORAGE_UNAVAILABLE) when storage fails (logged).
    """
    rec = _recording_row(db, call_id)
    store = storage.get_storage()

    def presign():
        if not store.exists(rec.storage_key):
            raise storage.FileNotFound(rec.storage_key)
        return store.presigned_url(rec.storage_key, expires_in)

    url = _read_storage(rec.storage_key, presign)
    return RecordingLink(url=url, content_type=_playback_type(rec), filename=rec.storage_key)
