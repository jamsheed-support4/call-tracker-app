"""Unit tests for app.services.recording_service, called directly with a DB
session (no HTTP). Storage is the in-memory FakeStorage from conftest. The API
behaviour is pinned separately in test_recordings.py."""
import ast
import io
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import models
from app.db.session import SessionLocal
from app.services import audio_convert, recording_service
from app.services.errors import Forbidden, NotFound, Unavailable, ValidationFailed
from app.services.recording_service import (
    CALL_NOT_FOUND, CALL_NOT_YOURS, FILE_MISSING, NO_RECORDING, STORAGE_UNAVAILABLE,
    PENDING_RECORDINGS_MAX, PENDING_RECORDINGS_WINDOW,
)
from conftest import add_call, add_device, add_recording

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(clean_db):
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def make_agent(make_user):
    """An agent with a bare device row; no pairing, no HTTP."""
    def make(name=None):
        a = make_user(role="agent", name=name)
        a.device_id = add_device(a.id)
        return a
    return make


def upload(db, agent, client_call_id, audio=b"audio", filename="rec.m4a",
           content_type="audio/mp4", user_id=None):
    return recording_service.upload_recording(
        db, user_id or agent.id, agent.device_id, client_call_id,
        audio, filename, content_type,
    )


def recording_row(call_id):
    s = SessionLocal()
    try:
        return s.query(models.Recording).filter(models.Recording.call_id == call_id).one_or_none()
    finally:
        s.close()


def status_of(call_id):
    s = SessionLocal()
    try:
        return s.get(models.Call, call_id).recording_status
    finally:
        s.close()


def test_service_does_not_import_fastapi():
    tree = ast.parse(Path(recording_service.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "fastapi" not in imported and "starlette" not in imported


# ---------- upload_recording ----------

def test_owner_upload_stores_file_row_and_status(db, make_agent, fake_storage):
    a = make_agent()
    call_id = add_call(a, client_call_id="c1")
    result = upload(db, a, "c1", b"12345", "rec.mp3", "audio/mpeg")
    assert result == recording_service.UploadResult(f"{call_id}.mp3", 5, "audio/mpeg")
    assert fake_storage.files == {f"{call_id}.mp3": (b"12345", "audio/mpeg")}
    rec = recording_row(call_id)
    assert (rec.storage_key, rec.size_bytes, rec.mime_type) == (f"{call_id}.mp3", 5, "audio/mpeg")
    assert status_of(call_id) == "uploaded"


def test_upload_accepts_a_file_object(db, make_agent, fake_storage):
    a = make_agent()
    call_id = add_call(a, client_call_id="c1")
    assert upload(db, a, "c1", io.BytesIO(b"from-file")).size_bytes == 9
    assert fake_storage.files[f"{call_id}.m4a"] == (b"from-file", "audio/mp4")


def test_upload_defaults_missing_extension_and_type(db, make_agent, fake_storage):
    a = make_agent()
    call_id = add_call(a, client_call_id="c1")
    result = upload(db, a, "c1", b"x", filename=None, content_type=None)
    assert (result.storage_key, result.content_type) == (f"{call_id}.m4a", "audio/mp4")


def test_non_owner_upload_is_forbidden_and_stores_nothing(db, make_agent, fake_storage):
    owner, other = make_agent(), make_agent()
    call_id = add_call(owner, client_call_id="c1")
    file = io.BytesIO(b"audio")
    with pytest.raises(Forbidden) as e:
        upload(db, owner, "c1", file, user_id=other.id)
    assert e.value.message == CALL_NOT_YOURS
    assert file.tell() == 0  # rejected before the file was read
    assert fake_storage.files == {}
    assert recording_row(call_id) is None
    assert status_of(call_id) == "pending"


def test_upload_unknown_call_is_not_found(db, make_agent, fake_storage):
    a = make_agent()
    add_call(a, client_call_id="c1")
    with pytest.raises(NotFound) as e:
        upload(db, a, "nope")
    assert e.value.message == CALL_NOT_FOUND
    # Right client_call_id, wrong device: also not found.
    with pytest.raises(NotFound):
        recording_service.upload_recording(
            db, a.id, str(uuid.uuid4()), "c1", b"x", "r.m4a", "audio/mp4")
    assert fake_storage.files == {}


def test_upload_malformed_device_id_is_validation_failed(db, make_agent):
    a = make_agent()
    with pytest.raises(ValidationFailed) as e:
        recording_service.upload_recording(db, a.id, "not-a-uuid", "c1", b"x", None, None)
    assert e.value.message == "device_id must be a valid UUID"


def test_upload_amr_is_converted(db, make_agent, fake_storage, monkeypatch):
    seen = {}

    def fake_convert(data, ext):
        seen["args"] = (data, ext)
        return b"converted"

    monkeypatch.setattr(audio_convert, "to_m4a", fake_convert)
    a = make_agent()
    call_id = add_call(a, client_call_id="c1")
    result = upload(db, a, "c1", b"amr", "rec.AMR", "audio/amr")
    assert seen["args"] == (b"amr", ".amr")
    assert result == recording_service.UploadResult(f"{call_id}.m4a", 9, "audio/mp4")
    assert fake_storage.files == {f"{call_id}.m4a": (b"converted", "audio/mp4")}
    assert recording_row(call_id).mime_type == "audio/mp4"


def test_upload_converted_by_declared_type(db, make_agent, fake_storage, monkeypatch):
    monkeypatch.setattr(audio_convert, "to_m4a", lambda data, ext: b"m4a")
    a = make_agent()
    call_id = add_call(a, client_call_id="c1")
    upload(db, a, "c1", b"3gp", "blob", "audio/3gpp")
    assert fake_storage.files == {f"{call_id}.m4a": (b"m4a", "audio/mp4")}


def test_upload_conversion_failure_keeps_original(db, make_agent, fake_storage, monkeypatch, caplog):
    def boom(data, ext):
        raise RuntimeError("ffmpeg died")

    monkeypatch.setattr(audio_convert, "to_m4a", boom)
    a = make_agent()
    call_id = add_call(a, client_call_id="c1")
    result = upload(db, a, "c1", b"amr-bytes", "rec.amr", "audio/amr")
    assert result == recording_service.UploadResult(f"{call_id}.amr", 9, "audio/amr")
    assert fake_storage.files == {f"{call_id}.amr": (b"amr-bytes", "audio/amr")}
    assert status_of(call_id) == "uploaded"
    assert "Recording conversion failed" in caplog.text


@pytest.mark.parametrize("filename, declared, key_ext, stored_type", [
    ("recording", "audio/amr", ".amr", "audio/amr"),        # was .m4a + audio/amr
    (None, "audio/amr-wb", ".awb", "audio/amr-wb"),
    ("rec.m4a", "audio/3gpp", ".3gp", "audio/3gpp"),         # declared type wins
    ("rec.amr", "video/3gpp2; codecs=x", ".3g2", "video/3gpp2"),
    ("rec.amr", None, ".amr", "audio/amr"),                  # was .amr + None-derived type
    ("rec.awb", "application/octet-stream", ".awb", "audio/amr-wb"),  # was octet-stream
    ("rec.3gpp", "audio/3gpp", ".3gp", "audio/3gpp"),        # type's own extension
])
def test_conversion_failure_stores_real_format(db, make_agent, fake_storage, monkeypatch,
                                               filename, declared, key_ext, stored_type):
    def boom(data, ext):
        raise RuntimeError("ffmpeg died")

    monkeypatch.setattr(audio_convert, "to_m4a", boom)
    a = make_agent()
    call_id = add_call(a, client_call_id="c1")
    result = upload(db, a, "c1", b"orig", filename, declared)
    assert (result.storage_key, result.content_type) == (f"{call_id}{key_ext}", stored_type)
    assert fake_storage.files == {f"{call_id}{key_ext}": (b"orig", stored_type)}
    rec = recording_row(call_id)
    assert (rec.storage_key, rec.mime_type) == (f"{call_id}{key_ext}", stored_type)
    assert recording_service.get_recording_audio(db, call_id).content_type == stored_type


def test_reupload_replaces_the_row(db, make_agent, fake_storage):
    a = make_agent()
    call_id = add_call(a, client_call_id="c1")
    upload(db, a, "c1", b"111", "a.mp3", "audio/mpeg")
    upload(db, a, "c1", b"22222", "b.m4a", "audio/mp4")
    rec = recording_row(call_id)
    assert (rec.storage_key, rec.size_bytes, rec.mime_type) == (f"{call_id}.m4a", 5, "audio/mp4")
    s = SessionLocal()
    assert s.query(models.Recording).count() == 1
    s.close()
    # The old file (other extension) is deleted after the commit.
    assert fake_storage.files == {f"{call_id}.m4a": (b"22222", "audio/mp4")}


def test_reupload_same_key_keeps_the_new_file(db, make_agent, fake_storage):
    a = make_agent()
    call_id = add_call(a, client_call_id="c1")
    upload(db, a, "c1", b"111", "a.mp3", "audio/mpeg")
    upload(db, a, "c1", b"22222", "b.mp3", "audio/mpeg")
    assert fake_storage.files == {f"{call_id}.mp3": (b"22222", "audio/mpeg")}


def test_reupload_deletes_old_file_only_after_commit(db, make_agent, fake_storage, monkeypatch):
    a = make_agent()
    call_id = add_call(a, client_call_id="c1")
    upload(db, a, "c1", b"111", "a.mp3", "audio/mpeg")
    seen = {}

    def delete(key):
        # The committed row, read from a separate session, already points at the new file.
        s = SessionLocal()
        seen["key_in_db"] = s.query(models.Recording).filter_by(call_id=call_id).one().storage_key
        s.close()
        seen["deleted"] = key
        fake_storage.files.pop(key)

    monkeypatch.setattr(fake_storage, "delete", delete)
    upload(db, a, "c1", b"22222", "b.m4a", "audio/mp4")
    assert seen == {"key_in_db": f"{call_id}.m4a", "deleted": f"{call_id}.mp3"}


def test_reupload_failed_delete_is_logged_not_raised(db, make_agent, fake_storage, monkeypatch, caplog):
    a = make_agent()
    call_id = add_call(a, client_call_id="c1")
    upload(db, a, "c1", b"111", "a.mp3", "audio/mpeg")

    def broken(key):
        raise ConnectionError("bucket unreachable")

    monkeypatch.setattr(fake_storage, "delete", broken)
    result = upload(db, a, "c1", b"22222", "b.m4a", "audio/mp4")
    assert result.storage_key == f"{call_id}.m4a"
    assert recording_row(call_id).storage_key == f"{call_id}.m4a"
    assert status_of(call_id) == "uploaded"
    assert f"Could not delete replaced recording {call_id}.mp3 from storage" in caplog.text
    assert "bucket unreachable" in caplog.text
    # The old file stays behind as an orphan; the new one is stored.
    assert set(fake_storage.files) == {f"{call_id}.mp3", f"{call_id}.m4a"}


# ---------- pending_recordings ----------

def pending_ids(db, agent, now=NOW):
    return [c.client_call_id for c in recording_service.pending_recordings(db, agent.id, now=now)]


def test_pending_filters(db, make_agent):
    a, other = make_agent(), make_agent()
    h = timedelta(hours=1)
    add_call(a, "incoming", NOW - 3 * h, 40, client_call_id="p-old")
    add_call(a, "outgoing", NOW - h, 20, client_call_id="p-new")
    add_call(a, "outgoing", NOW - 2 * h, 20, status="not_found", client_call_id="p-nf")
    add_call(a, "outgoing", NOW - 2 * h, 20, status="uploaded", client_call_id="x-up")
    add_call(a, "outgoing", NOW - 2 * h, 20, status="not_needed", client_call_id="x-nn")
    add_call(a, "outgoing", NOW - 2 * h, 0, client_call_id="x-zero")
    add_call(a, "missed", NOW - 2 * h, 15, status="pending", client_call_id="x-missed")
    add_call(a, " Rejected", NOW - 2 * h, 15, status="pending", client_call_id="x-rej")
    add_call(a, "BLOCKED", NOW - 2 * h, 15, status="pending", client_call_id="x-blocked")
    add_call(a, "outgoing", NOW - PENDING_RECORDINGS_WINDOW - h, 20, client_call_id="x-8days")
    add_call(a, "outgoing", NOW - PENDING_RECORDINGS_WINDOW, 20, client_call_id="p-edge")
    add_call(other, "outgoing", NOW - 2 * h, 20, client_call_id="x-other")
    assert pending_ids(db, a) == ["p-new", "p-nf", "p-old", "p-edge"]  # newest first


def test_pending_null_status_is_listed(db, make_agent):
    a = make_agent()
    call_id = add_call(a, started_at=NOW - timedelta(hours=1), client_call_id="n1")
    db.query(models.Call).filter(models.Call.id == call_id).update(
        {models.Call.recording_status: None})
    db.commit()
    assert pending_ids(db, a) == ["n1"]


def test_pending_is_capped(db, make_agent, monkeypatch):
    monkeypatch.setattr(recording_service, "PENDING_RECORDINGS_MAX", 2)
    a = make_agent()
    for i in range(3):
        add_call(a, started_at=NOW - timedelta(minutes=i + 1), client_call_id=f"p{i}")
    assert pending_ids(db, a) == ["p0", "p1"]
    assert PENDING_RECORDINGS_MAX == 500


def test_pending_defaults_to_the_clock(db, make_agent):
    a = make_agent()
    add_call(a, started_at=datetime.now(timezone.utc) - timedelta(hours=1), client_call_id="now")
    assert [c.client_call_id for c in recording_service.pending_recordings(db, a.id)] == ["now"]


# ---------- get_recording_audio ----------

def test_get_recording_audio_present(db, make_agent, fake_storage):
    a = make_agent()
    call_id = add_call(a)
    add_recording(call_id, f"{call_id}.m4a", mime_type="audio/amr")
    fake_storage.files[f"{call_id}.m4a"] = (b"amr-data", "audio/amr")
    audio = recording_service.get_recording_audio(db, call_id)
    # The stored mime_type wins over the extension; existing rows are read as they are.
    assert audio == recording_service.RecordingAudio(
        b"amr-data", "audio/amr", "m4a", f"{call_id}.m4a")


@pytest.mark.parametrize("mime", [None, "", "application/octet-stream"])
def test_get_recording_audio_unusable_stored_mime_uses_extension(db, make_agent, fake_storage, mime):
    a = make_agent()
    call_id = add_call(a)
    add_recording(call_id, f"{call_id}.wav", mime_type=mime)
    fake_storage.files[f"{call_id}.wav"] = (b"RIFF", "audio/wav")
    assert recording_service.get_recording_audio(db, call_id).content_type == "audio/wav"


def test_get_recording_audio_unknown_extension_uses_stored_mime(db, make_agent, fake_storage):
    a = make_agent()
    call_id = add_call(a)
    add_recording(call_id, f"{call_id}.xyz", mime_type="audio/x-custom")
    fake_storage.files[f"{call_id}.xyz"] = (b"d", "audio/x-custom")
    audio = recording_service.get_recording_audio(db, call_id)
    assert (audio.content_type, audio.format) == ("audio/x-custom", "xyz")


def test_get_recording_audio_no_recording(db, make_agent):
    a = make_agent()
    for target in (add_call(a), str(uuid.uuid4())):
        with pytest.raises(NotFound) as e:
            recording_service.get_recording_audio(db, target)
        assert e.value.message == NO_RECORDING


def test_get_recording_audio_file_missing(db, make_agent):
    a = make_agent()
    call_id = add_call(a)
    add_recording(call_id, f"{call_id}.m4a")
    with pytest.raises(NotFound) as e:
        recording_service.get_recording_audio(db, call_id)
    assert e.value.message == FILE_MISSING


def test_get_recording_audio_storage_error_is_unavailable(db, make_agent, fake_storage, monkeypatch, caplog):
    def broken(key):
        raise ConnectionError("bucket unreachable")

    monkeypatch.setattr(fake_storage, "get", broken)
    a = make_agent()
    call_id = add_call(a)
    add_recording(call_id, f"{call_id}.m4a")
    with pytest.raises(Unavailable) as e:
        recording_service.get_recording_audio(db, call_id)
    assert e.value.message == STORAGE_UNAVAILABLE
    assert f"Could not read recording {call_id}.m4a from storage" in caplog.text
    assert "bucket unreachable" in caplog.text


def test_get_recording_audio_malformed_id(db):
    with pytest.raises(ValidationFailed) as e:
        recording_service.get_recording_audio(db, "not-a-uuid")
    assert e.value.message == "call_id must be a valid UUID"


def test_upload_then_read_back(db, make_agent):
    a = make_agent()
    call_id = add_call(a, client_call_id="rt")
    upload(db, a, "rt", b"RIFF", "r.wav", "audio/wav")
    audio = recording_service.get_recording_audio(db, call_id)
    assert (audio.data, audio.content_type, audio.format) == (b"RIFF", "audio/wav", "wav")
