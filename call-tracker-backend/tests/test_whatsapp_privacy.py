"""Privacy: WhatsApp room audio is never stored.

Cube ACR sometimes keeps recording after a WhatsApp call ends. Uploads are
trimmed to 0 s .. duration_sec + 30 s before anything is stored, unanswered
calls' files are ignored, Cube-only calls' files are withheld (unless
STORE_UNCONFIRMED_WHATSAPP_AUDIO), and a stored Cube recording merged into a
call is cut to that call. Real ffmpeg (imageio-ffmpeg) and real audio files;
storage is conftest's in-memory FakeStorage.
"""
import logging
import os
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone

import imageio_ffmpeg
import pytest

from app import models
from app.core import config
from app.db.session import SessionLocal
from app.services import audio_trim, health_service, whatsapp_merge
from conftest import add_call, add_recording

MIN = 60


def _make_audio(path: str, seconds: int, codec: list[str]) -> None:
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                    "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=8000:duration={seconds}",
                    "-ac", "1", "-ar", "8000", *codec, path], check=True, capture_output=True, timeout=300)


@pytest.fixture(scope="session")
def audio_files():
    """name -> bytes: AMR (what Cube makes) and M4A files of given lengths."""
    work = tempfile.mkdtemp(prefix="test-wa-audio-")
    amr = ["-c:a", "libopencore_amrnb", "-b:a", "12.2k"]
    m4a = ["-c:a", "aac", "-b:a", "16k"]
    specs = {
        "98min.amr": (98 * MIN, amr),
        "20min.amr": (20 * MIN, amr),
        "90s.m4a": (90, m4a),
        "60s.m4a": (60, m4a),
        "20min.m4a": (20 * MIN, m4a),
    }
    out = {}
    for name, (sec, codec) in specs.items():
        path = os.path.join(work, name)
        _make_audio(path, sec, codec)
        with open(path, "rb") as f:
            out[name] = f.read()
    return out


def seconds_of(data: bytes, ext: str = ".m4a") -> float:
    fd, path = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        sec = audio_trim.probe_seconds(path)
        assert sec is not None
        return sec
    finally:
        os.remove(path)


def wa_batch(api, agent, key, direction="incoming", duration=60, source="notification", started_at=None):
    started = started_at or datetime.now(timezone.utc) - timedelta(hours=1)
    res = api.post("/calls/batch", headers=agent.headers, json={
        "device_id": agent.device_id, "user_id": agent.id,
        "calls": [{"channel": "whatsapp", "client_key": key, "direction": direction, "source": source,
                   "contact_name": "Lija James", "started_at": started.isoformat(), "duration_sec": duration}],
    })
    assert res.status_code == 200, res.text
    return res.json()


def upload(api, agent, key, data, filename="Cube_WhatsApp.amr", content_type="audio/amr"):
    return api.post("/recordings/upload", headers=agent.headers,
                    data={"device_id": agent.device_id, "client_key": key},
                    files={"file": (filename, data, content_type)})


def call_by_key(key):
    db = SessionLocal()
    try:
        c = db.query(models.Call).filter(models.Call.client_key == key).one()
        rec = db.query(models.Recording).filter(models.Recording.call_id == c.id).first()
        db.expunge_all()
        return c, rec
    finally:
        db.close()


# ---------- answered calls: trimmed ----------

def test_98_min_cube_file_on_4_min_call_stores_about_4_30(api, agent, fake_storage, audio_files, caplog):
    wa_batch(api, agent, "k-1", "incoming", 4 * MIN)
    caplog.set_level(logging.INFO, logger="app.services.recording_service")
    res = upload(api, agent, "k-1", audio_files["98min.amr"])
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "uploaded"

    call, rec = call_by_key("k-1")
    assert call.recording_status == "uploaded"
    # Only the trimmed M4A is stored: the 98-min original never reached storage.
    assert list(fake_storage.files) == [f"{call.id}.m4a"]
    data, ctype = fake_storage.files[f"{call.id}.m4a"]
    assert ctype == "audio/mp4"
    assert seconds_of(data) == pytest.approx(4 * MIN + 30, abs=2)
    # AMR has no length in its header: ffmpeg estimates it from the bitrate (a few % off).
    assert rec.source_duration_sec == pytest.approx(98 * MIN, rel=0.05)
    assert rec.stored_duration_sec == pytest.approx(270, abs=2)
    assert res.json()["size_bytes"] == len(data)

    # One log line per upload: call id, file length, stored length, seconds trimmed.
    [line] = [r.getMessage() for r in caplog.records if "WhatsApp recording stored" in r.getMessage()]
    m = re.search(r"call (\S+), file ([\d.]+) s, stored ([\d.]+) s, trimmed ([\d.]+) s", line)
    assert m, line
    assert m.group(1) == call.id
    assert float(m.group(2)) == pytest.approx(98 * MIN, rel=0.05)
    assert float(m.group(3)) == pytest.approx(270, abs=2)
    assert float(m.group(4)) == pytest.approx(float(m.group(2)) - float(m.group(3)), abs=0.2)


def test_short_file_within_the_call_is_stored_as_it_came(api, agent, fake_storage, audio_files):
    wa_batch(api, agent, "k-1", "outgoing", 75)  # keeps up to 105 s; the file is 90 s
    assert upload(api, agent, "k-1", audio_files["90s.m4a"], "rec.m4a", "audio/mp4").status_code == 200
    call, rec = call_by_key("k-1")
    assert fake_storage.files == {f"{call.id}.m4a": (audio_files["90s.m4a"], "audio/mp4")}
    assert (rec.source_duration_sec, rec.stored_duration_sec) == (90, 90)


def test_reupload_of_a_grown_file_is_still_trimmed(api, agent, fake_storage, audio_files):
    # Cube kept appending: the phone uploads the same call's file again, now 20 min.
    wa_batch(api, agent, "k-1", "incoming", 60)
    assert upload(api, agent, "k-1", audio_files["60s.m4a"], "rec.m4a", "audio/mp4").status_code == 200
    assert upload(api, agent, "k-1", audio_files["20min.m4a"], "rec.m4a", "audio/mp4").status_code == 200
    call, rec = call_by_key("k-1")
    [(key, (data, _))] = fake_storage.files.items()
    assert key == f"{call.id}.m4a"
    assert seconds_of(data) == pytest.approx(90, abs=2)
    assert rec.source_duration_sec == pytest.approx(20 * MIN, abs=2)
    assert rec.stored_duration_sec == pytest.approx(90, abs=2)


def test_untrimmable_file_is_never_stored(api, agent, fake_storage):
    wa_batch(api, agent, "k-1", "incoming", 60)
    res = upload(api, agent, "k-1", b"not audio at all", "rec.m4a", "audio/mp4")
    assert res.status_code == 503
    assert fake_storage.files == {}
    call, rec = call_by_key("k-1")
    assert rec is None and call.recording_status == "pending"
    assert call.recording_trim_failures == 1


def test_third_failed_trim_withholds_the_call_and_returns_200(api, admin, agent, fake_storage, caplog):
    wa_batch(api, agent, "k-1", "incoming", 60)
    # 1st and 2nd: 503, the phone retries; the call is still wanted.
    for n in (1, 2):
        assert upload(api, agent, "k-1", b"not audio", "rec.m4a", "audio/mp4").status_code == 503
        call, _ = call_by_key("k-1")
        assert (call.recording_status, call.recording_trim_failures) == ("pending", n)
        assert [p["client_key"] for p in api.get("/recordings/pending", headers=agent.headers).json()] == ["k-1"]
    # 3rd: withheld, 200, so the phone stops; nothing stored.
    res = upload(api, agent, "k-1", b"not audio", "rec.m4a", "audio/mp4")
    assert res.status_code == 200
    assert res.json() == {"status": "withheld", "size_bytes": 0}
    assert fake_storage.files == {}
    call, rec = call_by_key("k-1")
    assert rec is None
    assert (call.recording_status, call.recording_trim_failures) == ("withheld", 3)
    assert "3 of 3" in caplog.text and "withheld: Couldn't trim recording" in caplog.text
    # No longer asked for; the dashboard says why.
    assert api.get("/recordings/pending", headers=agent.headers).json() == []
    assert wa_batch(api, agent, "k-1", "incoming", 60)["need_recording_keys"] == []
    [item] = api.get("/admin/calls", headers=admin.headers).json()["items"]
    assert (item["recording_state"], item["recording_reason"]) == ("withheld", "Couldn't trim recording")
    # Not "Cube kept recording": that is about over-long files, not unreadable ones.
    assert "cube_kept_recording" not in _issue_codes(agent)


def test_a_good_upload_after_failed_trims_is_still_stored(api, agent, fake_storage, audio_files):
    wa_batch(api, agent, "k-1", "incoming", 60)
    for _ in range(3):
        upload(api, agent, "k-1", b"not audio", "rec.m4a", "audio/mp4")
    res = upload(api, agent, "k-1", audio_files["20min.m4a"], "rec.m4a", "audio/mp4")
    assert res.status_code == 200 and res.json()["status"] == "uploaded"
    call, rec = call_by_key("k-1")
    assert call.recording_status == "uploaded"
    assert rec.stored_duration_sec == pytest.approx(90, abs=2)


def test_failed_trims_keep_an_earlier_recording(api, agent, fake_storage, audio_files):
    wa_batch(api, agent, "k-1", "incoming", 60)
    assert upload(api, agent, "k-1", audio_files["60s.m4a"], "rec.m4a", "audio/mp4").status_code == 200
    for _ in range(2):
        assert upload(api, agent, "k-1", b"not audio", "rec.m4a", "audio/mp4").status_code == 503
    assert upload(api, agent, "k-1", b"not audio", "rec.m4a", "audio/mp4").status_code == 200
    call, rec = call_by_key("k-1")
    assert call.recording_status == "uploaded" and rec is not None
    assert list(fake_storage.files.values()) == [(audio_files["60s.m4a"], "audio/mp4")]


# ---------- unanswered calls: never stored ----------

@pytest.mark.parametrize("direction,duration", [("missed", 0), ("rejected", 0), ("incoming", 0), ("outgoing", 0)])
def test_unanswered_call_file_is_never_stored_and_reuploads_are_ignored(
        api, agent, fake_storage, audio_files, direction, duration):
    wa_batch(api, agent, "k-1", direction, duration)
    for _ in range(2):
        res = upload(api, agent, "k-1", audio_files["20min.amr"])
        assert res.status_code == 200
        assert res.json() == {"status": "not_needed", "size_bytes": 0}
    assert fake_storage.files == {}
    call, rec = call_by_key("k-1")
    assert rec is None and call.recording_status == "not_needed"
    assert api.get("/recordings/pending", headers=agent.headers).json() == []


# ---------- Cube-only calls: withheld ----------

def test_cube_only_call_audio_is_withheld(api, admin, agent, fake_storage, audio_files):
    assert wa_batch(api, agent, "cube-1", "unknown", 20 * MIN, source="cube")["need_recording_keys"] == ["cube-1"]
    for _ in range(2):  # a re-upload is withheld too
        res = upload(api, agent, "cube-1", audio_files["20min.amr"])
        assert res.status_code == 200
        assert res.json() == {"status": "withheld", "size_bytes": 0}
    assert fake_storage.files == {}
    call, rec = call_by_key("cube-1")
    assert rec is None and call.recording_status == "withheld"
    # Not asked for again.
    assert api.get("/recordings/pending", headers=agent.headers).json() == []
    assert wa_batch(api, agent, "cube-1", "unknown", 20 * MIN, source="cube")["need_recording_keys"] == []
    # Dashboard: withheld, with the reason (no player).
    [item] = api.get("/admin/calls", headers=admin.headers).json()["items"]
    assert (item["recording_state"], item["recording_reason"]) == ("withheld", "No confirmed call")


def test_cube_only_audio_stored_trimmed_when_flag_on(api, agent, fake_storage, audio_files, monkeypatch):
    monkeypatch.setattr(config.upload_settings, "store_unconfirmed_whatsapp_audio", True)
    wa_batch(api, agent, "cube-1", "unknown", 60, source="cube")
    res = upload(api, agent, "cube-1", audio_files["20min.amr"])
    assert res.status_code == 200 and res.json()["status"] == "uploaded"
    call, rec = call_by_key("cube-1")
    assert call.recording_status == "uploaded"
    [(key, (data, _))] = fake_storage.files.items()
    assert key == f"{call.id}.m4a"
    assert seconds_of(data) == pytest.approx(90, abs=2)


def test_withheld_cube_call_merged_later_gets_trimmed_audio(api, agent, fake_storage, audio_files):
    # Cube file first (withheld), then the notification of the same answered call.
    t = datetime.now(timezone.utc) - timedelta(hours=1)
    wa_batch(api, agent, "cube-1", "unknown", 20 * MIN, source="cube", started_at=t + timedelta(seconds=3))
    assert upload(api, agent, "cube-1", audio_files["20min.amr"]).json()["status"] == "withheld"
    body = wa_batch(api, agent, "notif-1", "incoming", 2 * MIN, started_at=t)
    assert body["need_recording_keys"] == ["notif-1"]
    # An old app uploads under the Cube key: trimmed to the kept call.
    assert wa_batch(api, agent, "cube-1", "unknown", 20 * MIN, source="cube",
                    started_at=t + timedelta(seconds=3))["need_recording_keys"] == ["cube-1"]
    assert upload(api, agent, "cube-1", audio_files["20min.amr"]).json()["status"] == "uploaded"
    kept, rec = call_by_key("notif-1")
    [(key, (data, _))] = fake_storage.files.items()
    assert key == f"{kept.id}.m4a"
    assert seconds_of(data) == pytest.approx(150, abs=2)


# ---------- merge: a stored Cube recording is cut to the kept call ----------

def test_merged_cube_recording_is_trimmed_to_the_kept_call(api, agent, fake_storage, audio_files, monkeypatch):
    monkeypatch.setattr(config.upload_settings, "store_unconfirmed_whatsapp_audio", True)
    t = datetime.now(timezone.utc) - timedelta(hours=1)
    wa_batch(api, agent, "cube-1", "unknown", 20 * MIN, source="cube", started_at=t + timedelta(seconds=3))
    assert upload(api, agent, "cube-1", audio_files["20min.amr"]).json()["status"] == "uploaded"
    cube, _ = call_by_key("cube-1")
    assert seconds_of(fake_storage.files[f"{cube.id}.m4a"][0]) == pytest.approx(20 * MIN, abs=2)

    wa_batch(api, agent, "notif-1", "incoming", 2 * MIN, started_at=t)  # merges, then trims
    kept, rec = call_by_key("notif-1")
    assert kept.recording_status == "uploaded"
    assert list(fake_storage.files) == [f"{kept.id}.m4a"]  # the untrimmed Cube object is deleted
    assert seconds_of(fake_storage.files[f"{kept.id}.m4a"][0]) == pytest.approx(150, abs=2)
    assert rec.storage_key == f"{kept.id}.m4a"
    assert rec.stored_duration_sec == pytest.approx(150, abs=2)
    assert rec.source_duration_sec == pytest.approx(20 * MIN, rel=0.05)  # AMR: estimated


def test_merged_recording_already_within_the_call_is_left_alone(api, agent, fake_storage, audio_files,
                                                                 monkeypatch):
    # A 60 s Cube file (stored, 60 s) merged into a 2-min call: nothing to cut,
    # so the stored object isn't touched.
    monkeypatch.setattr(config.upload_settings, "store_unconfirmed_whatsapp_audio", True)
    t = datetime.now(timezone.utc) - timedelta(hours=1)
    wa_batch(api, agent, "cube-1", "unknown", 60, source="cube", started_at=t + timedelta(seconds=3))
    assert upload(api, agent, "cube-1", audio_files["60s.m4a"], "rec.m4a", "audio/mp4").status_code == 200
    cube, _ = call_by_key("cube-1")
    wa_batch(api, agent, "notif-1", "incoming", 2 * MIN, started_at=t)
    kept, rec = call_by_key("notif-1")
    assert rec.storage_key == f"{cube.id}.m4a"
    assert fake_storage.files == {f"{cube.id}.m4a": (audio_files["60s.m4a"], "audio/mp4")}


@pytest.mark.parametrize("stored,duration,within", [(None, 120, False), (150, 120, True), (152, 120, True),
                                                     (153, 120, False), (60, 0, False)])
def test_within_call(stored, duration, within):
    rec = models.Recording(stored_duration_sec=stored)
    assert whatsapp_merge._within_call(rec, models.Call(duration_sec=duration)) is within


def test_merge_trim_failure_deletes_the_audio_and_asks_again(clean_db, agent, fake_storage):
    kept = add_call(agent, "incoming", duration=120, channel="whatsapp", client_key="n", source="notification")
    add_recording(kept, "cube-call.amr", mime_type="audio/amr")
    fake_storage.files["cube-call.amr"] = (b"not audio", "audio/amr")
    db = SessionLocal()
    whatsapp_merge.trim_stored_recording(db, kept)
    db.close()
    assert fake_storage.files == {}
    db = SessionLocal()
    assert db.query(models.Recording).count() == 0
    assert db.get(models.Call, kept).recording_status == "pending"
    db.close()


# ---------- cellular recordings: unchanged ----------

def test_phone_call_recording_is_stored_untouched(api, agent, fake_storage, audio_files):
    call_id = add_call(agent, "outgoing", duration=4 * MIN, client_call_id="c-1")
    res = api.post("/recordings/upload", headers=agent.headers,
                   data={"device_id": agent.device_id, "client_call_id": "c-1"},
                   files={"file": ("rec.m4a", audio_files["20min.m4a"], "audio/mp4")})
    assert res.status_code == 200
    assert fake_storage.files == {f"{call_id}.m4a": (audio_files["20min.m4a"], "audio/mp4")}
    db = SessionLocal()
    rec = db.query(models.Recording).filter(models.Recording.call_id == call_id).one()
    assert (rec.source_duration_sec, rec.stored_duration_sec) == (None, None)
    db.close()


# ---------- Agent health: "Cube kept recording after call" ----------

def _issue_codes(agent):
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        [a] = health_service.agent_health(db, since=now - timedelta(days=7), now=now).agents
        return {i.code: i for i in a.issues}
    finally:
        db.close()


def _wa_call_with_lengths(agent, source_sec, stored_sec, started_at=None, device_id=None):
    call_id = add_call(agent, "incoming", duration=60, channel="whatsapp", client_key=os.urandom(4).hex(),
                       source="notification", started_at=started_at, device_id=device_id)
    add_recording(call_id, f"{call_id}.m4a")
    db = SessionLocal()
    rec = db.query(models.Recording).filter(models.Recording.call_id == call_id).one()
    rec.source_duration_sec, rec.stored_duration_sec = source_sec, stored_sec
    db.commit()
    db.close()


def test_health_flags_upload_trimmed_by_over_5_min(clean_db, agent):
    _wa_call_with_lengths(agent, 90 + 4 * MIN, 90)   # trimmed 4 min: fine
    assert "cube_kept_recording" not in _issue_codes(agent)
    _wa_call_with_lengths(agent, 98 * MIN, 270)      # trimmed 93.5 min
    issue = _issue_codes(agent)["cube_kept_recording"]
    assert issue.title == "Cube kept recording after call"
    assert "1 recording trimmed by over 5 min" in issue.detail


def test_health_flags_withheld_upload(clean_db, agent):
    add_call(agent, "unknown", duration=300, channel="whatsapp", client_key="c", source="cube", status="withheld")
    issue = _issue_codes(agent)["cube_kept_recording"]
    assert "1 recording withheld (call not confirmed)" in issue.detail


def test_health_overrun_only_counts_the_last_7_days(clean_db, agent):
    _wa_call_with_lengths(agent, 98 * MIN, 270, started_at=datetime.now(timezone.utc) - timedelta(days=8))
    assert "cube_kept_recording" not in _issue_codes(agent)
