"""POST /recordings/upload, GET /recordings/pending, GET /admin/calls/{id}/recording.

Storage is the in-memory FakeStorage from conftest (no real bucket)."""
import uuid
from datetime import datetime, timedelta, timezone

from app import models
from app.db.session import SessionLocal
from app.services import audio_convert
from conftest import add_call, add_recording


def upload(api, agent, client_call_id, filename="rec.m4a", data=b"audio-bytes",
           content_type="audio/mp4", device_id=None):
    return api.post(
        "/recordings/upload",
        headers=agent.headers,
        data={"device_id": device_id or agent.device_id, "client_call_id": client_call_id},
        files={"file": (filename, data, content_type)},
    )


def recordings_for(call_id):
    db = SessionLocal()
    try:
        return db.query(models.Recording).filter(models.Recording.call_id == call_id).all()
    finally:
        db.close()


def call_status(call_id):
    db = SessionLocal()
    try:
        return db.get(models.Call, call_id).recording_status
    finally:
        db.close()


# ---------- upload ----------

def test_upload_stores_file_and_marks_call(api, agent, fake_storage):
    call_id = add_call(agent, client_call_id="c-1")
    res = upload(api, agent, "c-1", filename="rec.mp3", data=b"12345", content_type="audio/mpeg")
    assert res.status_code == 200
    assert res.json() == {"status": "uploaded", "size_bytes": 5}

    assert fake_storage.files == {f"{call_id}.mp3": (b"12345", "audio/mpeg")}
    [rec] = recordings_for(call_id)
    assert (rec.storage_key, rec.size_bytes, rec.mime_type) == (f"{call_id}.mp3", 5, "audio/mpeg")
    assert call_status(call_id) == "uploaded"


def test_reupload_replaces_recording(api, agent, fake_storage):
    call_id = add_call(agent, client_call_id="c-1")
    upload(api, agent, "c-1", filename="a.mp3", data=b"111", content_type="audio/mpeg")
    res = upload(api, agent, "c-1", filename="b.m4a", data=b"22222", content_type="audio/mp4")
    assert res.json() == {"status": "uploaded", "size_bytes": 5}
    [rec] = recordings_for(call_id)
    assert (rec.storage_key, rec.size_bytes, rec.mime_type) == (f"{call_id}.m4a", 5, "audio/mp4")
    # The old file (other extension) is deleted.
    assert fake_storage.files == {f"{call_id}.m4a": (b"22222", "audio/mp4")}


def test_reupload_succeeds_when_old_file_delete_fails(api, agent, fake_storage, monkeypatch, caplog):
    call_id = add_call(agent, client_call_id="c-1")
    upload(api, agent, "c-1", filename="a.mp3", data=b"111", content_type="audio/mpeg")

    def broken(key):
        raise ConnectionError("bucket unreachable")

    monkeypatch.setattr(fake_storage, "delete", broken)
    res = upload(api, agent, "c-1", filename="b.m4a", data=b"22222", content_type="audio/mp4")
    assert res.status_code == 200
    assert res.json() == {"status": "uploaded", "size_bytes": 5}
    [rec] = recordings_for(call_id)
    assert rec.storage_key == f"{call_id}.m4a"
    assert f"Could not delete replaced recording {call_id}.mp3 from storage" in caplog.text


def test_upload_amr_is_converted(api, agent, fake_storage, monkeypatch):
    seen = {}

    def fake_convert(data, ext):
        seen["args"] = (data, ext)
        return b"converted"

    monkeypatch.setattr(audio_convert, "to_m4a", fake_convert)
    call_id = add_call(agent, client_call_id="c-1")
    res = upload(api, agent, "c-1", filename="rec.AMR", data=b"amr", content_type="audio/amr")
    assert res.json() == {"status": "uploaded", "size_bytes": 9}
    assert seen["args"] == (b"amr", ".amr")
    assert fake_storage.files == {f"{call_id}.m4a": (b"converted", "audio/mp4")}
    [rec] = recordings_for(call_id)
    assert rec.mime_type == "audio/mp4"


def test_upload_converted_by_declared_type(api, agent, fake_storage, monkeypatch):
    monkeypatch.setattr(audio_convert, "to_m4a", lambda data, ext: b"m4a")
    call_id = add_call(agent, client_call_id="c-1")
    upload(api, agent, "c-1", filename="blob", content_type="audio/3gpp")
    assert set(fake_storage.files) == {f"{call_id}.m4a"}


def test_upload_conversion_failure_keeps_original(api, agent, fake_storage, monkeypatch):
    def boom(data, ext):
        raise RuntimeError("ffmpeg failed")

    monkeypatch.setattr(audio_convert, "to_m4a", boom)
    call_id = add_call(agent, client_call_id="c-1")
    res = upload(api, agent, "c-1", filename="rec.3gp", data=b"orig", content_type="audio/3gpp")
    assert res.json() == {"status": "uploaded", "size_bytes": 4}
    assert fake_storage.files == {f"{call_id}.3gp": (b"orig", "audio/3gpp")}


def test_upload_conversion_failure_names_file_by_its_real_type(api, admin, agent, fake_storage, monkeypatch):
    def boom(data, ext):
        raise RuntimeError("ffmpeg failed")

    monkeypatch.setattr(audio_convert, "to_m4a", boom)
    call_id = add_call(agent, client_call_id="c-1")
    # No usable extension: the declared type decides (was stored as .m4a).
    upload(api, agent, "c-1", filename="recording", data=b"amr", content_type="audio/amr")
    assert fake_storage.files == {f"{call_id}.amr": (b"amr", "audio/amr")}
    [rec] = recordings_for(call_id)
    assert (rec.storage_key, rec.mime_type) == (f"{call_id}.amr", "audio/amr")
    res = api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers)
    assert (res.content, res.headers["content-type"]) == (b"amr", "audio/amr")


def test_upload_without_extension_defaults_to_m4a_key(api, agent, fake_storage):
    call_id = add_call(agent, client_call_id="c-1")
    upload(api, agent, "c-1", filename="recording", content_type="application/octet-stream")
    assert fake_storage.files == {f"{call_id}.m4a": (b"audio-bytes", "application/octet-stream")}


def test_upload_unknown_call_is_404(api, agent, fake_storage):
    add_call(agent, client_call_id="c-1")
    res = upload(api, agent, "nope")
    assert res.status_code == 404
    assert res.json() == {"detail": "Call not found"}
    res = upload(api, agent, "c-1", device_id=str(uuid.uuid4()))
    assert res.status_code == 404
    assert res.json() == {"detail": "Call not found"}
    assert fake_storage.files == {}


def test_upload_missing_parts_is_422(api, agent):
    res = api.post("/recordings/upload", headers=agent.headers,
                   data={"device_id": agent.device_id, "client_call_id": "x"})
    assert res.status_code == 422


def test_upload_malformed_device_id_is_422(api, agent, fake_storage):
    add_call(agent, client_call_id="c-1")
    res = upload(api, agent, "c-1", device_id="not-a-uuid")
    assert res.status_code == 422
    assert res.json() == {"detail": "device_id must be a valid UUID"}
    assert fake_storage.files == {}


def test_cannot_upload_to_another_agents_call(api, admin, new_agent, fake_storage):
    a, b = new_agent(), new_agent()
    call_id = add_call(a, client_call_id="mine")
    for caller in (b, admin):
        res = upload(api, caller, "mine", device_id=a.device_id, data=b"evil")
        assert res.status_code == 403
        assert res.json() == {"detail": "This call belongs to another user"}
    assert fake_storage.files == {}
    assert recordings_for(call_id) == []
    assert call_status(call_id) == "pending"


def test_cannot_replace_another_agents_recording(api, new_agent, fake_storage):
    a, b = new_agent(), new_agent()
    call_id = add_call(a, client_call_id="mine")
    assert upload(api, a, "mine", data=b"real").status_code == 200
    assert upload(api, b, "mine", device_id=a.device_id, data=b"evil").status_code == 403
    assert fake_storage.files == {f"{call_id}.m4a": (b"real", "audio/mp4")}


# ---------- pending ----------

def test_pending_lists_only_calls_missing_audio(api, agent, new_agent):
    now = datetime.now(timezone.utc)
    other = new_agent()
    add_call(agent, "incoming", now - timedelta(hours=3), 40, "+911", "Ravi", client_call_id="p-old")
    add_call(agent, "outgoing", now - timedelta(hours=1), 20, "+912", None, client_call_id="p-new")
    add_call(agent, "outgoing", now - timedelta(hours=2), 20, status="not_found", client_call_id="p-nf")
    add_call(agent, "outgoing", now - timedelta(hours=2), 20, status="uploaded", client_call_id="x-up")
    add_call(agent, "outgoing", now - timedelta(hours=2), 0, client_call_id="x-zero")
    add_call(agent, "missed", now - timedelta(hours=2), 15, status="pending", client_call_id="x-missed")
    add_call(agent, " Rejected", now - timedelta(hours=2), 15, status="pending", client_call_id="x-rej")
    add_call(agent, "outgoing", now - timedelta(days=8), 20, client_call_id="x-8days")
    add_call(other, "outgoing", now - timedelta(hours=2), 20, client_call_id="x-other")

    res = api.get("/recordings/pending", headers=agent.headers)
    assert res.status_code == 200
    body = res.json()
    assert [p["client_call_id"] for p in body] == ["p-new", "p-nf", "p-old"]  # newest first
    assert set(body[2]) == {"client_call_id", "phone_number", "contact_name", "started_at", "duration_sec"}
    assert body[2]["phone_number"] == "+911"
    assert body[2]["contact_name"] == "Ravi"
    assert body[2]["duration_sec"] == 40
    assert datetime.fromisoformat(body[2]["started_at"]) == now - timedelta(hours=3)


def test_pending_null_status_is_listed(api, agent):
    call_id = add_call(agent, client_call_id="n1")
    db = SessionLocal()
    db.query(models.Call).filter(models.Call.id == call_id).update({models.Call.recording_status: None})
    db.commit()
    db.close()
    assert [p["client_call_id"] for p in api.get("/recordings/pending", headers=agent.headers).json()] == ["n1"]


def test_pending_empty(api, agent):
    assert api.get("/recordings/pending", headers=agent.headers).json() == []


# ---------- playback ----------

def test_playback(api, admin, agent, fake_storage):
    call_id = add_call(agent)
    add_recording(call_id, f"{call_id}.m4a", mime_type="audio/amr")
    fake_storage.files[f"{call_id}.m4a"] = (b"amr-data", "audio/amr")
    res = api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers)
    assert res.status_code == 200
    assert res.content == b"amr-data"
    # The stored mime_type wins over the extension.
    assert res.headers["content-type"] == "audio/amr"


def test_playback_unusable_stored_mime_uses_extension(api, admin, agent, fake_storage):
    for mime in (None, "application/octet-stream"):
        call_id = add_call(agent)
        add_recording(call_id, f"{call_id}.mp3", mime_type=mime)
        fake_storage.files[f"{call_id}.mp3"] = (b"d", "audio/mpeg")
        res = api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers)
        assert res.headers["content-type"] == "audio/mpeg"


def test_playback_unknown_extension_uses_stored_mime(api, admin, agent, fake_storage):
    call_id = add_call(agent)
    add_recording(call_id, f"{call_id}.xyz", mime_type="audio/x-custom")
    fake_storage.files[f"{call_id}.xyz"] = (b"d", "audio/x-custom")
    res = api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers)
    assert res.headers["content-type"] == "audio/x-custom"


def test_playback_after_upload_round_trip(api, admin, agent):
    call_id = add_call(agent, client_call_id="rt")
    upload(api, agent, "rt", filename="r.wav", data=b"RIFF", content_type="audio/wav")
    res = api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers)
    assert (res.status_code, res.content, res.headers["content-type"]) == (200, b"RIFF", "audio/wav")


def test_playback_no_recording(api, admin, agent):
    call_id = add_call(agent)
    for target in (call_id, str(uuid.uuid4())):
        res = api.get(f"/admin/calls/{target}/recording", headers=admin.headers)
        assert res.status_code == 404
        assert res.json() == {"detail": "No recording"}


def test_playback_file_missing_from_storage(api, admin, agent):
    call_id = add_call(agent)
    add_recording(call_id, f"{call_id}.m4a")
    res = api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers)
    assert res.status_code == 404
    assert res.json() == {"detail": "File missing"}


def test_playback_storage_error_is_503(api, admin, agent, fake_storage, monkeypatch):
    def broken(key):
        raise ConnectionError("bucket unreachable")

    monkeypatch.setattr(fake_storage, "get", broken)
    call_id = add_call(agent)
    add_recording(call_id, f"{call_id}.m4a")
    res = api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers)
    assert res.status_code == 503
    assert res.json() == {"detail": "Recording storage unavailable, try again later"}


def test_playback_malformed_call_id_is_422(api, admin):
    res = api.get("/admin/calls/not-a-uuid/recording", headers=admin.headers)
    assert res.status_code == 422
    assert res.json() == {"detail": "call_id must be a valid UUID"}
