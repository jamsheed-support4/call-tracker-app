"""POST /recordings/upload, GET /recordings/pending, GET /admin/calls/{id}/recording.

Storage is the in-memory FakeStorage from conftest (no real bucket)."""
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import models, storage
from app.core import config
from app.db.session import SessionLocal
from app.services import recording_service
from app.storage.local import LocalStorage
from conftest import add_call, add_recording


@pytest.fixture(autouse=True)
def _placeholder_audio(fake_trim):
    """WhatsApp uploads here are placeholder bytes: no real trimming (that is
    test_whatsapp_privacy.py). Phone uploads never trim, so they're unaffected."""


def upload(api, agent, client_call_id, filename="rec.m4a", data=b"audio-bytes",
           content_type="audio/mp4", device_id=None, client_key=None):
    form = {"device_id": device_id or agent.device_id}
    if client_call_id is not None:
        form["client_call_id"] = client_call_id
    if client_key is not None:
        form["client_key"] = client_key
    return api.post(
        "/recordings/upload",
        headers=agent.headers,
        data=form,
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


def test_upload_storage_error_is_503(api, agent, fake_storage, monkeypatch):
    def broken(key, fileobj, content_type):
        raise ConnectionError("bucket unreachable")

    monkeypatch.setattr(fake_storage, "put", broken)
    call_id = add_call(agent, client_call_id="c-1")
    res = upload(api, agent, "c-1")
    assert res.status_code == 503
    assert res.json() == {"detail": "Recording storage unavailable, try again later"}
    assert recordings_for(call_id) == []
    assert call_status(call_id) == "pending"


def test_upload_amr_is_converted(api, agent, fake_storage, fake_conversion):
    seen = fake_conversion(b"converted")
    call_id = add_call(agent, client_call_id="c-1")
    res = upload(api, agent, "c-1", filename="rec.AMR", data=b"amr", content_type="audio/amr")
    assert res.json() == {"status": "uploaded", "size_bytes": 9}
    assert seen == [(b"amr", ".amr")]
    assert fake_storage.files == {f"{call_id}.m4a": (b"converted", "audio/mp4")}
    [rec] = recordings_for(call_id)
    assert rec.mime_type == "audio/mp4"


def test_upload_converted_by_declared_type(api, agent, fake_storage, fake_conversion):
    fake_conversion(b"m4a")
    call_id = add_call(agent, client_call_id="c-1")
    upload(api, agent, "c-1", filename="blob", content_type="audio/3gpp")
    assert set(fake_storage.files) == {f"{call_id}.m4a"}


def test_upload_conversion_failure_keeps_original(api, agent, fake_storage, fake_conversion):
    fake_conversion(RuntimeError("ffmpeg failed"))
    call_id = add_call(agent, client_call_id="c-1")
    res = upload(api, agent, "c-1", filename="rec.3gp", data=b"orig", content_type="audio/3gpp")
    assert res.json() == {"status": "uploaded", "size_bytes": 4}
    assert fake_storage.files == {f"{call_id}.3gp": (b"orig", "audio/3gpp")}


def test_upload_conversion_failure_names_file_by_its_real_type(api, admin, agent, fake_storage, fake_conversion):
    fake_conversion(RuntimeError("ffmpeg failed"))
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
    assert set(body[2]) == {"client_call_id", "phone_number", "contact_name", "started_at", "duration_sec",
                            "channel", "client_key"}
    assert (body[2]["channel"], body[2]["client_key"]) == ("phone", None)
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

    monkeypatch.setattr(fake_storage, "open", broken)
    call_id = add_call(agent)
    add_recording(call_id, f"{call_id}.m4a")
    res = api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers)
    assert res.status_code == 503
    assert res.json() == {"detail": "Recording storage unavailable, try again later"}


def test_playback_malformed_call_id_is_422(api, admin):
    res = api.get("/admin/calls/not-a-uuid/recording", headers=admin.headers)
    assert res.status_code == 422
    assert res.json() == {"detail": "call_id must be a valid UUID"}


# ---------- size limit ----------

@pytest.fixture
def limit(monkeypatch):
    def set_limit(n):
        monkeypatch.setattr(config.upload_settings, "max_upload_bytes", n)
    return set_limit


def test_over_limit_upload_is_413_marks_too_large_and_stores_nothing(api, agent, fake_storage, limit):
    limit(2_000_000)
    call_id = add_call(agent, client_call_id="big")
    res = upload(api, agent, "big", data=b"x" * 2_000_001)
    assert res.status_code == 413
    assert res.json() == {"detail": "Recording too large (max 2 MB)"}
    assert fake_storage.files == {}
    assert recordings_for(call_id) == []
    assert call_status(call_id) == "too_large"


def test_default_limit_message_is_50_mb(api, agent, monkeypatch):
    # Nothing is read for the check, so a fake size is enough: a file object
    # that claims to be 50,000,001 bytes long when measured.
    assert config.upload_settings.max_upload_bytes == 50_000_000
    call_id = add_call(agent, client_call_id="big")
    real = recording_service._sized_upload
    monkeypatch.setattr(recording_service, "_sized_upload",
                        lambda audio, limit, cleanup: (real(audio, limit, cleanup)[0], 50_000_001))
    res = upload(api, agent, "big")
    assert (res.status_code, res.json()) == (413, {"detail": "Recording too large (max 50 MB)"})
    assert call_status(call_id) == "too_large"


def test_over_limit_after_conversion_is_413(api, agent, fake_storage, fake_conversion, limit):
    limit(10)
    fake_conversion(b"y" * 11)
    call_id = add_call(agent, client_call_id="c-1")
    res = upload(api, agent, "c-1", filename="rec.amr", data=b"amr", content_type="audio/amr")
    assert res.status_code == 413
    assert res.json() == {"detail": "Recording too large (max 1e-05 MB)"}
    assert fake_storage.files == {}
    assert recordings_for(call_id) == []
    assert call_status(call_id) == "too_large"


def test_too_large_call_leaves_pending_and_need_recording(api, agent, limit):
    limit(10)
    now = datetime.now(timezone.utc)
    started = (now - timedelta(hours=1)).isoformat()
    batch = {"device_id": agent.device_id, "user_id": agent.id, "calls": [
        {"client_call_id": "big", "direction": "outgoing", "started_at": started, "duration_sec": 30},
        {"client_call_id": "ok", "direction": "outgoing", "duration_sec": 30,
         "started_at": (now - timedelta(minutes=30)).isoformat()},
    ]}
    res = api.post("/calls/batch", headers=agent.headers, json=batch)
    assert sorted(res.json()["need_recording"]) == ["big", "ok"]
    assert sorted(p["client_call_id"] for p in api.get("/recordings/pending", headers=agent.headers).json()) \
        == ["big", "ok"]

    assert upload(api, agent, "big", data=b"x" * 11).status_code == 413

    pending = api.get("/recordings/pending", headers=agent.headers).json()
    assert [p["client_call_id"] for p in pending] == ["ok"]
    # A resent batch doesn't ask for it either.
    assert api.post("/calls/batch", headers=agent.headers, json=batch).json()["need_recording"] == ["ok"]


def test_later_valid_upload_for_too_large_call_is_accepted(api, admin, agent, fake_storage, limit):
    limit(10)
    call_id = add_call(agent, client_call_id="c-1")
    assert upload(api, agent, "c-1", data=b"x" * 11).status_code == 413
    assert call_status(call_id) == "too_large"
    res = upload(api, agent, "c-1", data=b"fits")
    assert (res.status_code, res.json()) == (200, {"status": "uploaded", "size_bytes": 4})
    assert call_status(call_id) == "uploaded"
    assert api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers).content == b"fits"


def test_too_large_shows_in_admin_call_list(api, admin, agent, limit):
    limit(10)
    call_id = add_call(agent, client_call_id="c-1")
    upload(api, agent, "c-1", data=b"x" * 11)
    calls = api.get("/admin/calls", headers=admin.headers).json()
    rows = calls["items"]
    [row] = [c for c in rows if c["id"] == call_id]
    assert row["recording_status"] == "too_large"


# ---------- streamed playback ----------

def test_streamed_playback_returns_identical_bytes_and_length(api, admin, agent, fake_storage):
    call_id = add_call(agent)
    data = os.urandom(3 * recording_service.CHUNK_BYTES + 17)  # several chunks
    add_recording(call_id, f"{call_id}.m4a", mime_type="audio/mp4")
    fake_storage.files[f"{call_id}.m4a"] = (data, "audio/mp4")
    res = api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers)
    assert res.status_code == 200
    assert res.content == data
    assert res.headers["content-length"] == str(len(data))
    assert res.headers["content-type"] == "audio/mp4"
    assert "accept-ranges" not in res.headers
    assert fake_storage.opened[0].closed


def test_streamed_playback_from_local_disk(api, admin, agent, monkeypatch, tmp_path):
    # The real LocalStorage backend, end to end: upload, then stream it back.
    local = LocalStorage(str(tmp_path / "rec"))
    monkeypatch.setattr(storage, "get_storage", lambda: local)
    call_id = add_call(agent, client_call_id="disk")
    data = os.urandom(recording_service.CHUNK_BYTES + 5)
    assert upload(api, agent, "disk", filename="r.mp3", data=data, content_type="audio/mpeg").status_code == 200
    res = api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers)
    assert (res.content, res.headers["content-length"], res.headers["content-type"]) \
        == (data, str(len(data)), "audio/mpeg")


# ---------- WhatsApp calls ----------

def wa_batch(api, agent, key, direction="incoming", duration=60, **kw):
    started = kw.pop("started_at", datetime.now(timezone.utc) - timedelta(hours=1))
    return api.post("/calls/batch", headers=agent.headers, json={
        "device_id": agent.device_id, "user_id": agent.id,
        "calls": [{"channel": "whatsapp", "client_key": key, "direction": direction,
                   "started_at": started.isoformat(), "duration_sec": duration, **kw}],
    })


def test_late_cube_recording_attaches_to_synced_whatsapp_call(api, admin, agent, fake_storage, fake_conversion):
    # Synced first from the notification; Cube's .amr turns up minutes later.
    seen = fake_conversion(b"converted")
    assert wa_batch(api, agent, "k-1", source="notification").json()["need_recording_keys"] == ["k-1"]
    [pending] = api.get("/recordings/pending", headers=agent.headers).json()
    assert (pending["channel"], pending["client_key"], pending["client_call_id"]) == ("whatsapp", "k-1", "wa:k-1")

    res = upload(api, agent, None, client_key="k-1", filename="Cube_WhatsApp_123.amr", data=b"amr",
                 content_type="audio/amr")
    assert res.status_code == 200
    assert seen == [(b"amr", ".amr")]  # the same AMR conversion as dialer recordings
    db = SessionLocal()
    call = db.query(models.Call).filter(models.Call.client_key == "k-1").one()
    call_id, status = call.id, call.recording_status
    db.close()
    assert status == "uploaded"
    assert fake_storage.files == {f"{call_id}.m4a": (b"converted", "audio/mp4")}
    assert api.get("/recordings/pending", headers=agent.headers).json() == []
    assert wa_batch(api, agent, "k-1").json()["need_recording_keys"] == []  # resend: no longer wanted
    assert api.get(f"/admin/calls/{call_id}/recording", headers=admin.headers).content == b"converted"


def test_whatsapp_call_with_no_talk_time_or_cube_only_stores_no_audio(api, agent, fake_storage):
    # Privacy: 0 s (not_needed) is ignored, a Cube-only call is withheld; both a 200.
    wa_batch(api, agent, "z", "outgoing", 0)
    wa_batch(api, agent, "u", "unknown", 30, source="cube")
    for key in ("z", "u"):
        assert upload(api, agent, None, client_key=key).status_code == 200
    assert fake_storage.files == {}
    db = SessionLocal()
    try:
        assert {c.client_key: c.recording_status for c in db.query(models.Call).all()} == {
            "z": "not_needed", "u": "withheld"}
    finally:
        db.close()


def test_cube_only_call_with_talk_time_is_in_the_pending_list(api, agent, fake_storage):
    # A failed first upload is retried from /recordings/pending, by client_key.
    wa_batch(api, agent, "cube-1", "unknown", 30, source="cube")
    wa_batch(api, agent, "cube-0", "unknown", 0, source="cube")          # no talk time
    wa_batch(api, agent, "notif-u", "unknown", 30, source="notification")  # not Cube-only
    pending = api.get("/recordings/pending", headers=agent.headers).json()
    assert [(p["client_call_id"], p["client_key"], p["channel"]) for p in pending] == [
        ("wa:cube-1", "cube-1", "whatsapp")]
    assert upload(api, agent, None, client_key="cube-1").status_code == 200
    assert api.get("/recordings/pending", headers=agent.headers).json() == []


@pytest.mark.parametrize("direction,channel,source,wanted", [
    ("unknown", "whatsapp", "cube", True),
    (" UNKNOWN ", "whatsapp", "cube", True),
    ("unknown", "whatsapp", "notification", False),
    ("unknown", "whatsapp", None, False),
    ("unknown", "phone", "cube", False),
    ("incoming", "whatsapp", "cube", True),     # incoming/outgoing: wanted as before
    ("outgoing", "phone", None, True),
    ("missed", "whatsapp", "cube", False),
    (None, "whatsapp", "cube", False),
])
def test_wants_recording_python_and_sql_agree(clean_db, direction, channel, source, wanted):
    from sqlalchemy import String, literal, select

    from app.core.constants import wants_recording, wants_recording_sql
    from app.db.session import engine

    assert wants_recording(direction, channel, source) is wanted
    row = SimpleNamespace(direction=literal(direction, String), channel=literal(channel, String),
                          source=literal(source, String))
    with engine.connect() as conn:
        assert bool(conn.execute(select(wants_recording_sql(row))).scalar()) is wanted


def test_upload_by_wa_client_call_id_also_works(api, agent, fake_storage):
    wa_batch(api, agent, "k-2")
    assert upload(api, agent, "wa:k-2").status_code == 200


def test_client_key_wins_over_client_call_id(api, agent, fake_storage):
    call_id = add_call(agent, client_call_id="c-1")
    wa_batch(api, agent, "k-3")
    assert upload(api, agent, "c-1", client_key="k-3").status_code == 200
    assert call_status(call_id) == "pending"


def test_upload_unknown_client_key_is_404(api, agent, fake_storage):
    add_call(agent, client_call_id="k-4")  # a phone call whose id happens to equal the key
    res = upload(api, agent, None, client_key="k-4")
    assert res.status_code == 404
    assert fake_storage.files == {}


@pytest.mark.parametrize("form", [{}, {"client_key": "  "}, {"client_call_id": ""}])
def test_upload_without_call_id_or_key_is_422(api, agent, fake_storage, form):
    res = api.post("/recordings/upload", headers=agent.headers,
                   data={"device_id": agent.device_id, **form}, files={"file": ("a.m4a", b"x", "audio/mp4")})
    assert res.status_code == 422
    assert fake_storage.files == {}
