"""WhatsApp duplicates: a Cube-only fallback call and the notification call of
the same real call are merged (services/whatsapp_merge.py), in /calls/batch
(either order) and by scripts/merge_whatsapp_duplicates.py; the recording
state the dashboard shows for WhatsApp calls (call_service.recording_state)."""
import csv
import io
import logging
from datetime import datetime, timedelta, timezone

import pytest

from app import models
from app.core import config
from app.db.session import SessionLocal
from conftest import add_call, add_recording

T0 = datetime(2026, 11, 18, 6, 0, tzinfo=timezone.utc)  # 11:30 IST
NOTIF_NAME = "0016/2118 Lija James"   # WhatsApp's notification title
CUBE_NAME = "0016_2118 Lija James"    # Cube ACR's file name of the same contact
INTEGRATION_KEY = "test-integration-key-0123456789abcdef"


def at(seconds):
    return (T0 + timedelta(seconds=seconds)).isoformat()


def notif(key, direction="incoming", duration=120, start=0, name=NOTIF_NAME, **kw):
    return {"channel": "whatsapp", "source": "notification", "client_key": key, "direction": direction,
            "duration_sec": duration, "started_at": at(start), "contact_name": name, **kw}


def cube(key, duration=118, start=30, name=CUBE_NAME, **kw):
    """A v1.3.1 fallback call: what the app sends for a Cube file nothing matched."""
    return {"channel": "whatsapp", "source": "cube", "client_key": key, "direction": "unknown",
            "duration_sec": duration, "started_at": at(start), "contact_name": name, **kw}


def batch(api, agent, calls):
    res = api.post("/calls/batch", headers=agent.headers, json={
        "device_id": agent.device_id, "user_id": agent.id, "calls": calls})
    assert res.status_code == 200, res.text
    return res.json()


@pytest.fixture(autouse=True)
def _cube_audio_stored(fake_trim, monkeypatch):
    """These tests are about merging Cube files that have audio (rows from
    before the privacy fix, or STORE_UNCONFIRMED_WHATSAPP_AUDIO on), with
    placeholder bytes: no real trimming (test_whatsapp_privacy.py)."""
    monkeypatch.setattr(config.upload_settings, "store_unconfirmed_whatsapp_audio", True)


def upload(api, agent, key, data=b"cube-audio", device_id=None):
    return api.post("/recordings/upload", headers=agent.headers,
                    data={"device_id": device_id or agent.device_id, "client_key": key},
                    files={"file": ("whatsapp_rec.m4a", data, "audio/mp4")})


def wa_rows(user_id):
    db = SessionLocal()
    try:
        return (db.query(models.Call).filter(models.Call.user_id == user_id, models.Call.channel == "whatsapp")
                .order_by(models.Call.started_at).all())
    finally:
        db.close()


def recording_of(call_id):
    db = SessionLocal()
    try:
        return db.query(models.Recording).filter(models.Recording.call_id == call_id).first()
    finally:
        db.close()


def aliases():
    db = SessionLocal()
    try:
        return [(a.client_key, a.call_id) for a in db.query(models.CallKeyAlias).order_by(models.CallKeyAlias.client_key)]
    finally:
        db.close()


# ---------- Cube call arrives after the notification call (old APK, v1.3.1) ----------

def test_cube_after_notification_is_redirected_and_old_apk_upload_attaches(api, agent, admin, fake_storage):
    first = batch(api, agent, [notif("n1")])
    assert first["need_recording_keys"] == ["n1"]

    # The old app's fallback call: not stored, but its key is still asked for...
    res = batch(api, agent, [cube("cube-1")])
    assert res == {"received": 1, "need_recording": [], "duplicates_skipped": 1,
                   "need_recording_keys": ["cube-1"]}
    [row] = wa_rows(agent.id)
    assert (row.client_key, row.direction, row.duration_sec, row.recording_status) == ("n1", "incoming", 120, "pending")
    assert aliases() == [("cube-1", row.id)]

    # ...and the upload under the Cube key lands on the notification call.
    up = upload(api, agent, "cube-1")
    assert up.status_code == 200, up.text
    [row] = wa_rows(agent.id)
    assert row.recording_status == "uploaded"
    assert recording_of(row.id) is not None
    play = api.get(f"/admin/calls/{row.id}/recording", headers=admin.headers)
    assert play.status_code == 200 and play.content == b"cube-audio"

    # A resend of the Cube call (the app's retry) is skipped and no longer asked for.
    again = batch(api, agent, [cube("cube-1")])
    assert again == {"received": 1, "need_recording": [], "duplicates_skipped": 1, "need_recording_keys": []}
    assert len(wa_rows(agent.id)) == 1


def test_notification_keeps_its_own_key_for_new_apps(api, agent):
    batch(api, agent, [notif("n1")])
    batch(api, agent, [cube("cube-1")])
    assert upload(api, agent, "n1", b"v132-audio").status_code == 200  # v1.3.2 uploads by the notification key
    [row] = wa_rows(agent.id)
    assert row.recording_status == "uploaded"


def test_alias_is_per_device(api, agent, new_agent):
    batch(api, agent, [notif("n1")])
    batch(api, agent, [cube("cube-1")])
    other = new_agent(name="Other")
    assert upload(api, other, "cube-1").status_code == 404  # another agent's device: no alias there
    # Nor under another device_id: the alias belongs to the device row that made it.
    assert upload(api, agent, "cube-1", device_id=other.device_id).status_code == 404


# ---------- notification call arrives after the Cube call (late notification) ----------

def test_late_notification_takes_the_uploaded_recording(api, agent, admin, fake_storage):
    assert batch(api, agent, [cube("cube-1")])["need_recording_keys"] == ["cube-1"]
    assert upload(api, agent, "cube-1").status_code == 200
    [cube_row] = wa_rows(agent.id)
    key = recording_of(cube_row.id).storage_key

    res = batch(api, agent, [notif("n1", direction="outgoing", duration=125)])
    assert res == {"received": 1, "need_recording": [], "duplicates_skipped": 0, "need_recording_keys": []}
    [row] = wa_rows(agent.id)
    # The notification's type, direction and duration; the Cube call's recording.
    assert (row.client_key, row.source, row.direction, row.duration_sec, row.recording_status) == (
        "n1", "notification", "outgoing", 125, "uploaded")
    assert recording_of(row.id).storage_key == key
    assert aliases() == [("cube-1", row.id)]
    play = api.get(f"/admin/calls/{row.id}/recording", headers=admin.headers)
    assert play.status_code == 200 and play.content == b"cube-audio"


def test_late_notification_before_the_cube_upload(api, agent):
    batch(api, agent, [cube("cube-1")])
    batch(api, agent, [notif("n1")])
    [row] = wa_rows(agent.id)
    assert (row.client_key, row.recording_status) == ("n1", "pending")
    # The old app's pending upload (or its retry) still uses the Cube key.
    assert upload(api, agent, "cube-1").status_code == 200
    [row] = wa_rows(agent.id)
    assert row.recording_status == "uploaded"


def test_too_large_cube_status_moves_to_the_notification(api, agent, monkeypatch):
    monkeypatch.setattr(config.upload_settings, "max_upload_bytes", 3)
    batch(api, agent, [cube("cube-1")])
    assert upload(api, agent, "cube-1").status_code == 413
    batch(api, agent, [notif("n1")])
    [row] = wa_rows(agent.id)
    assert (row.client_key, row.recording_status) == ("n1", "too_large")


def test_both_in_one_batch(api, agent):
    res = batch(api, agent, [notif("n1"), cube("cube-1")])
    assert res["duplicates_skipped"] == 1
    assert res["need_recording_keys"] == ["n1", "cube-1"]
    [row] = wa_rows(agent.id)
    assert row.client_key == "n1"


def test_late_zero_second_notification_drops_a_ringing_cube_call_up_to_90_s(api, agent):
    # The app only sends finished calls: a 0 s notification call is final.
    batch(api, agent, [cube("cube-1", duration=90)])
    res = batch(api, agent, [notif("n1", direction="outgoing", duration=0)])
    assert res["duplicates_skipped"] == 0  # the dropped Cube call came in an earlier batch
    [row] = wa_rows(agent.id)
    assert (row.client_key, row.duration_sec) == ("n1", 0)


def test_missing_number_is_taken_from_the_cube_call(api, agent):
    batch(api, agent, [notif("n1")])
    batch(api, agent, [cube("cube-1", phone_number="+919847012345")])
    [row] = wa_rows(agent.id)
    assert (row.phone_number, row.phone_normalized) == ("+919847012345", "+919847012345")


# ---------- what is not merged ----------

@pytest.mark.parametrize("cube_kw", [
    {"name": "0016_2118 Lija Jane"},     # another contact
    {"start": 121},                      # Cube file over 2 minutes after the call
    {"start": -16},                      # Cube file over 15 s before the call
    {"start": -181},
])
def test_not_the_same_call(api, agent, cube_kw):
    batch(api, agent, [notif("n1")])
    res = batch(api, agent, [cube("cube-1", **cube_kw)])
    assert res["duplicates_skipped"] == 0
    assert len(wa_rows(agent.id)) == 2
    assert aliases() == []


@pytest.mark.parametrize("start", [-15, 0, 5, 120])
def test_cube_file_from_15_s_before_to_2_min_after_matches(api, agent, start):
    batch(api, agent, [notif("n1")])
    batch(api, agent, [cube("cube-1", start=start)])
    assert len(wa_rows(agent.id)) == 1


@pytest.mark.parametrize("order", ["notification_first", "cube_first"])
def test_rajeev_earlier_rejected_attempt_is_not_this_call(api, agent, fake_storage, caplog, order):
    # Production: notification '240/2030/Rajeev Manthara' incoming 19:47:45, 69 s;
    # Cube file '240_2030_Rajeev Manthara' 19:46:59, 3 s: an earlier rejected attempt.
    name_n, name_c = "240/2030/Rajeev Manthara", "240_2030_Rajeev Manthara"
    calls = [notif("n1", direction="incoming", duration=69, start=0, name=name_n),
             cube("cube-1", duration=3, start=-46, name=name_c)]
    if order == "cube_first":
        calls.reverse()
    with caplog.at_level(logging.WARNING, logger="app.services.whatsapp_merge"):
        results = [batch(api, agent, [c]) for c in calls]
    # No merge: the notification call keeps waiting for its own recording, no alias.
    [row] = wa_rows(agent.id)
    assert (row.client_key, row.duration_sec, row.recording_status) == ("n1", 69, "pending")
    assert aliases() == []
    # The 3 s file matched nothing: dropped (never asked for, so never uploaded).
    cube_result = results[1] if order == "notification_first" else results[0]
    assert cube_result["duplicates_skipped"] == 1 and cube_result["need_recording_keys"] == []
    assert fake_storage.files == {}
    [line] = [r.getMessage() for r in caplog.records if "short Cube call dropped" in r.getMessage()]
    assert "(3s" in line and name_c in line


@pytest.mark.parametrize("seconds", [0, 4])
def test_short_cube_file_matching_nothing_is_dropped_with_its_recording(api, agent, fake_storage, seconds):
    # A stored short Cube call with audio (before this rule): dropped when it's looked at again.
    call_id = add_call(agent, "unknown", T0, seconds, number=None, contact_name="Nobody", channel="whatsapp",
                       client_key="cube-1", source="cube", status="pending")
    fake_storage.files[f"{call_id}.m4a"] = (b"x", "audio/mp4")
    add_recording(call_id, f"{call_id}.m4a")
    res = batch(api, agent, [cube("cube-1", duration=seconds, name="Nobody", start=0)])
    assert res["duplicates_skipped"] == 1
    assert wa_rows(agent.id) == [] and fake_storage.files == {}


def test_cube_file_matching_nothing_5_s_or_longer_stays_a_cube_only_call(api, agent):
    res = batch(api, agent, [cube("cube-1", duration=5, name="Nobody")])
    assert res["duplicates_skipped"] == 0 and res["need_recording_keys"] == ["cube-1"]
    [row] = wa_rows(agent.id)
    assert (row.source, row.direction, row.recording_status) == ("cube", "unknown", "pending")


def test_other_device_or_agent_never_matches(api, agent, new_agent):
    other = new_agent(name="Other")
    batch(api, other, [notif("n1")])
    batch(api, agent, [cube("cube-1")])
    assert len(wa_rows(agent.id)) == 1 and len(wa_rows(other.id)) == 1


def test_notification_that_already_has_a_recording_takes_no_cube_call(api, agent, caplog):
    batch(api, agent, [notif("n1")])
    assert upload(api, agent, "n1").status_code == 200
    with caplog.at_level(logging.INFO, logger="app.services.whatsapp_merge"):
        res = batch(api, agent, [cube("cube-1")])
    assert res["duplicates_skipped"] == 0 and res["need_recording_keys"] == ["cube-1"]
    assert len(wa_rows(agent.id)) == 2   # undecided: kept as it is
    assert any("Cube call kept" in r.getMessage() for r in caplog.records)


def test_undecided_beats_an_unanswered_call_nearby(api, agent):
    # The answered call already has its recording; a missed call is also close.
    # The Cube file could be a second file of the answered call: never dropped as ringing.
    batch(api, agent, [notif("n1", start=-60), notif("n-missed", direction="missed", duration=0, start=25)])
    assert upload(api, agent, "n1").status_code == 200
    batch(api, agent, [cube("cube-1", duration=37)])
    assert {r.client_key for r in wa_rows(agent.id)} == {"n1", "n-missed", "cube-1"}


def test_closest_notification_wins_and_takes_only_one_cube_call(api, agent):
    batch(api, agent, [notif("n-early", start=-100), notif("n-close", start=20)])
    batch(api, agent, [cube("cube-1", start=30)])
    by_key = {r.client_key: r for r in wa_rows(agent.id)}
    assert set(by_key) == {"n-early", "n-close"}
    assert aliases() == [("cube-1", by_key["n-close"].id)]
    # A second Cube file of the same contact: the other free notification call takes it.
    batch(api, agent, [cube("cube-2", start=-90)])
    assert aliases() == [("cube-1", by_key["n-close"].id), ("cube-2", by_key["n-early"].id)]


def test_phone_calls_are_untouched(api, agent):
    res = batch(api, agent, [{"client_call_id": "p1", "direction": "incoming", "duration_sec": 60,
                              "started_at": at(0), "contact_name": NOTIF_NAME}, cube("cube-1")])
    assert res["need_recording"] == ["p1"] and res["need_recording_keys"] == ["cube-1"]
    assert len(wa_rows(agent.id)) == 1


# ---------- unanswered notification calls ----------

@pytest.mark.parametrize("cube_seconds", [3, 5, 37, 90])
@pytest.mark.parametrize("direction", ["missed", "outgoing", "rejected", "incoming"])
def test_cube_call_of_an_unanswered_call_is_dropped_up_to_90_s(api, agent, direction, cube_seconds):
    batch(api, agent, [notif("n1", direction=direction, duration=0)])
    res = batch(api, agent, [cube("cube-1", duration=cube_seconds)])
    assert res == {"received": 1, "need_recording": [], "duplicates_skipped": 1, "need_recording_keys": []}
    [row] = wa_rows(agent.id)
    assert row.client_key == "n1" and row.recording_status == "not_needed"
    assert aliases() == []
    # A resend (old app retrying) is dropped again, never stored.
    assert batch(api, agent, [cube("cube-1", duration=cube_seconds)])["duplicates_skipped"] == 1
    assert len(wa_rows(agent.id)) == 1


@pytest.mark.parametrize("cube_seconds", [5, 37])  # under 5 s it is dropped on arrival already
def test_ringing_recording_dropped_when_the_unanswered_notification_comes_late(
        api, agent, fake_storage, caplog, cube_seconds):
    batch(api, agent, [cube("cube-1", duration=cube_seconds)])
    assert upload(api, agent, "cube-1").status_code == 200
    [cube_row] = wa_rows(agent.id)
    key = recording_of(cube_row.id).storage_key
    assert key in fake_storage.files

    with caplog.at_level(logging.WARNING, logger="app.services.whatsapp_merge"):
        batch(api, agent, [notif("n1", direction="outgoing", duration=0)])
    [row] = wa_rows(agent.id)
    assert row.client_key == "n1"
    assert recording_of(cube_row.id) is None
    assert key not in fake_storage.files   # the ringing audio is removed from storage too
    # One log line with both ids, the contact name and the Cube duration.
    [line] = [r.getMessage() for r in caplog.records if "WhatsApp ringing dropped" in r.getMessage()]
    assert cube_row.id in line and row.id in line and f"({cube_seconds}s" in line and CUBE_NAME in line


SUMY_NOTIF = "0072/2111/SUMY (ASTRAL)"
SUMY_CUBE = "0072_2111_SUMY (ASTRAL)"


@pytest.mark.parametrize("order", ["notification_first", "cube_first"])
@pytest.mark.parametrize("cube_seconds", [91, 2910])
def test_long_cube_recording_on_an_unanswered_call_is_kept_undecided(
        api, agent, fake_storage, caplog, order, cube_seconds):
    # Production: missed '0072/2111/SUMY (ASTRAL)' with a 2910 s Cube file.
    # WhatsApp rings ~45 s: that long a file is not ringing we can be sure of.
    n = notif("n1", direction="missed", duration=0, name=SUMY_NOTIF)
    c = cube("cube-1", duration=cube_seconds, name=SUMY_CUBE)
    with caplog.at_level(logging.WARNING, logger="app.services.whatsapp_merge"):
        if order == "notification_first":
            batch(api, agent, [n])
            res = batch(api, agent, [c])
            assert res["duplicates_skipped"] == 0 and res["need_recording_keys"] == ["cube-1"]
            assert upload(api, agent, "cube-1").status_code == 200
        else:
            batch(api, agent, [c])
            assert upload(api, agent, "cube-1").status_code == 200
            batch(api, agent, [n])
    rows = wa_rows(agent.id)
    assert {r.client_key for r in rows} == {"n1", "cube-1"}
    cube_row = next(r for r in rows if r.client_key == "cube-1")
    assert cube_row.recording_status == "uploaded"
    assert recording_of(cube_row.id).storage_key in fake_storage.files
    assert aliases() == []
    lines = [r.getMessage() for r in caplog.records
             if "long Cube recording on unanswered call" in r.getMessage()]
    assert lines and cube_row.id in lines[0] and f"({cube_seconds}s" in lines[0] and SUMY_CUBE in lines[0]
    assert not [r for r in caplog.records if "ringing dropped" in r.getMessage()]


SWAPNA_NOTIF = "657/2023 Swapna"
SWAPNA_CUBE = "657_2023 Swapna"


@pytest.mark.parametrize("order", ["one_batch", "empty_first", "empty_last"])
def test_empty_cube_file_is_never_merged_the_recorded_one_is(api, agent, caplog, order):
    # Production: answered '657/2023 Swapna' (149 s) matched a 0 s file and a 69 s file.
    n = notif("n1", duration=149, name=SWAPNA_NOTIF)
    empty = cube("cube-0", duration=0, start=2, name=SWAPNA_CUBE)
    full = cube("cube-69", duration=69, start=4, name=SWAPNA_CUBE)
    with caplog.at_level(logging.WARNING, logger="app.services.whatsapp_merge"):
        if order == "one_batch":
            batch(api, agent, [n, empty, full])
        elif order == "empty_first":
            batch(api, agent, [n, empty])
            batch(api, agent, [full])
        else:
            batch(api, agent, [n, full])
            batch(api, agent, [empty])
    [row] = wa_rows(agent.id)
    assert row.client_key == "n1" and row.duration_sec == 149
    assert aliases() == [("cube-69", row.id)]
    assert [r for r in caplog.records if "empty Cube call dropped" in r.getMessage()]


def test_answered_notification_wins_over_an_unanswered_one(api, agent):
    batch(api, agent, [notif("n-missed", direction="missed", duration=0, start=25), notif("n1", start=-60)])
    batch(api, agent, [cube("cube-1", duration=3)])  # short, but an answered call matches
    assert aliases()[0][0] == "cube-1"
    assert {r.client_key for r in wa_rows(agent.id)} == {"n-missed", "n1"}


# ---------- nothing is counted twice ----------

def _merged_pair(api, agent):
    batch(api, agent, [cube("cube-1")])
    assert upload(api, agent, "cube-1").status_code == 200
    batch(api, agent, [notif("n1")])


def test_list_stats_csv_and_integrations_count_the_call_once(api, agent, admin, monkeypatch, frozen_clock):
    frozen_clock(T0 + timedelta(hours=3))
    _merged_pair(api, agent)
    # Also the other order.
    batch(api, agent, [notif("n2", start=3600)])
    batch(api, agent, [cube("cube-2", start=3630)])

    page = api.get("/admin/calls", headers=admin.headers, params={"channel": "whatsapp"}).json()
    assert page["total"] == 2
    assert {c["source"] for c in page["items"]} == {"notification"}

    [stat] = api.get("/admin/stats", headers=admin.headers).json()
    assert stat["by_channel"]["whatsapp"]["total_calls"] == 2

    summary = api.get("/admin/stats/summary", headers=admin.headers).json()
    assert summary["by_channel"]["whatsapp"]["total_calls"] == 2

    [health] = api.get("/admin/health", headers=admin.headers).json()["agents"]
    # The device never reported WhatsApp recording on: the call without audio
    # is left out of coverage, the recorded one counts once.
    assert (health["whatsapp_answered_calls"], health["whatsapp_recordings"],
            health["whatsapp_missing"]) == (1, 1, 0)

    export = api.get("/admin/calls/export", headers=admin.headers, params={"channel": "whatsapp"})
    rows = list(csv.reader(io.StringIO(export.content.decode("utf-8-sig"))))
    assert len(rows) == 1 + 2

    monkeypatch.setattr(config, "integration_settings",
                        config.IntegrationSettings(integration_api_key=INTEGRATION_KEY, _env_file=None))
    body = api.get("/integrations/calls", headers={"X-API-Key": INTEGRATION_KEY}).json()
    assert body["total"] == 2


# ---------- cleanup script ----------

def _old_duplicate(agent, key_n, key_c, start, notif_kw=None, cube_kw=None, cube_offset=30):
    """A pair stored before the merge existed (rows written directly)."""
    n = add_call(agent, channel="whatsapp", source="notification", client_key=key_n, number=None,
                 started_at=T0 + timedelta(seconds=start),
                 **({"direction": "incoming", "duration": 120, "contact_name": NOTIF_NAME} | (notif_kw or {})))
    c = add_call(agent, channel="whatsapp", source="cube", client_key=key_c, number=None,
                 started_at=T0 + timedelta(seconds=start + cube_offset),
                 **({"direction": "unknown", "duration": 118, "status": "pending", "contact_name": CUBE_NAME}
                    | (cube_kw or {})))
    return n, c


def test_cleanup_script_dry_run_then_apply(api, agent, new_agent, fake_storage):
    from scripts import merge_whatsapp_duplicates as script

    n1, c1 = _old_duplicate(agent, "n1", "c1", 0)
    fake_storage.files[f"{c1}.m4a"] = (b"audio", "audio/mp4")
    add_recording(c1, f"{c1}.m4a")
    # What production showed: outgoing 0 s, Cube ringing file of 5-37 s.
    n2, c2 = _old_duplicate(agent, "n2", "c2", 3600, notif_kw={"direction": "outgoing", "duration": 0},
                            cube_kw={"duration": 37})
    fake_storage.files[f"{c2}.m4a"] = (b"ring", "audio/mp4")
    add_recording(c2, f"{c2}.m4a")
    # Undecided: the answered call already has its own recording.
    n4, c4 = _old_duplicate(agent, "n4", "c4", 7200)
    add_recording(n4, f"{n4}.m4a")
    # The Rajeev case: Cube file 46 s BEFORE an answered call, 3 s long: not this
    # call (no merge); it matches nothing and is short, so it is dropped.
    n5, c5 = _old_duplicate(agent, "n5", "c5", 10800,
                            notif_kw={"duration": 69, "contact_name": "240/2030/Rajeev Manthara"},
                            cube_kw={"duration": 3, "contact_name": "240_2030_Rajeev Manthara"},
                            cube_offset=-46)
    fake_storage.files[f"{c5}.m4a"] = (b"rejected", "audio/mp4")
    add_recording(c5, f"{c5}.m4a")
    other = new_agent(name="Other")
    _old_duplicate(other, "n3", "c3", 0, cube_kw={"contact_name": "Somebody Else"})  # no match, 118 s: kept

    lines = []
    totals = script.run(apply=False, out=lines.append)
    assert (totals["merge"], totals["drop"], totals["keep"]) == (1, 2, 1)
    text = "\n".join(lines)
    assert agent.name in text and "Other" not in text
    assert NOTIF_NAME in text and CUBE_NAME in text and "MERGE" in text and "DROP" in text
    assert "KEEP (undecided" in text and "   37s" in text
    assert "none: short Cube file matching no call" in text and "240_2030_Rajeev Manthara" in text
    assert len(wa_rows(agent.id)) == 8  # dry run: nothing changed

    totals = script.run(apply=True, out=lines.append)
    assert (totals["merge"], totals["drop"], totals["keep"]) == (1, 2, 1)
    assert {r.id for r in wa_rows(agent.id)} == {n1, n2, n4, c4, n5}
    assert recording_of(n1).storage_key == f"{c1}.m4a"
    assert recording_of(n5) is None   # Rajeev's call kept its own state: no merge
    assert f"{c2}.m4a" not in fake_storage.files  # ringing audio deleted from storage
    assert f"{c5}.m4a" not in fake_storage.files  # the rejected attempt too
    assert aliases() == [("c1", n1)]
    assert len(wa_rows(other.id)) == 2

    # Idempotent: nothing left to merge or drop; the undecided pair is reported again.
    again = script.run(apply=True, out=lines.append)
    assert (again["merge"], again["drop"], again["keep"]) == (0, 0, 1)

    # An old app still uploading under the merged key reaches the kept call.
    assert upload(api, agent, "c1", b"again").status_code == 200


def test_cleanup_script_long_ringing_and_empty_files(agent, fake_storage):
    from scripts import merge_whatsapp_duplicates as script

    # SUMY: missed call, 2910 s Cube file -> KEEP (undecided), nothing deleted.
    n1, c1 = _old_duplicate(agent, "n1", "c1", 0,
                            notif_kw={"direction": "missed", "duration": 0, "contact_name": SUMY_NOTIF},
                            cube_kw={"duration": 2910, "status": "uploaded", "contact_name": SUMY_CUBE},
                            cube_offset=3)
    fake_storage.files[f"{c1}.m4a"] = (b"long", "audio/mp4")
    add_recording(c1, f"{c1}.m4a")
    # Swapna: answered 149 s; a 0 s not_needed file and a 69 s recorded one.
    n2, c2 = _old_duplicate(agent, "n2", "c2", 3600,
                            notif_kw={"duration": 149, "contact_name": SWAPNA_NOTIF},
                            cube_kw={"duration": 0, "status": "not_needed", "contact_name": SWAPNA_CUBE},
                            cube_offset=2)
    c3 = add_call(agent, channel="whatsapp", source="cube", client_key="c3", number=None,
                  started_at=T0 + timedelta(seconds=3604), direction="unknown", duration=69,
                  status="uploaded", contact_name=SWAPNA_CUBE)
    fake_storage.files[f"{c3}.m4a"] = (b"swapna", "audio/mp4")
    add_recording(c3, f"{c3}.m4a")
    # Several files for one answered call: the recorded one wins over a longer one without audio.
    n4, c4 = _old_duplicate(agent, "n4", "c4", 7200, cube_kw={"duration": 100}, cube_offset=1)
    c5 = add_call(agent, channel="whatsapp", source="cube", client_key="c5", number=None,
                  started_at=T0 + timedelta(seconds=7230), direction="unknown", duration=60,
                  status="uploaded", contact_name=CUBE_NAME)
    add_recording(c5, f"{c5}.m4a")

    lines = []
    totals = script.run(apply=False, out=lines.append)
    assert (totals["merge"], totals["drop"], totals["keep"]) == (2, 1, 2)
    text = "\n".join(lines)
    assert "KEEP (undecided: long Cube recording on unanswered call (> 90 s))" in text and " 2910s" in text
    assert "DROP (empty Cube file (0 s / no recording), never merged)" in text

    totals = script.run(apply=True, out=lines.append)
    assert (totals["merge"], totals["drop"], totals["keep"]) == (2, 1, 2)
    assert {r.id for r in wa_rows(agent.id)} == {n1, c1, n2, n4, c4}
    assert f"{c1}.m4a" in fake_storage.files and recording_of(c1) is not None   # SUMY untouched
    assert recording_of(n2).storage_key == f"{c3}.m4a"                          # Swapna got the 69 s file
    assert recording_of(n4).storage_key == f"{c5}.m4a"                          # recorded one first
    assert sorted(aliases()) == sorted([("c3", n2), ("c5", n4)])


def test_cleanup_script_agent_filter(agent, new_agent):
    from scripts import merge_whatsapp_duplicates as script

    _old_duplicate(agent, "n1", "c1", 0)
    other = new_agent(name="Other")
    _old_duplicate(other, "n2", "c2", 0)
    totals = script.run(apply=True, agent_email=other.email, out=lambda *_: None)
    assert totals["merge"] == 1
    assert len(wa_rows(agent.id)) == 2 and len(wa_rows(other.id)) == 1


# ---------- recording state on the dashboard (A3) ----------

NOW = T0 + timedelta(hours=2)


def heartbeat(api, agent, whatsapp_recording):
    sources = None if whatsapp_recording is None else {
        "whatsapp_tracking": True, "whatsapp_recording": whatsapp_recording, "notification_access": True}
    res = api.post("/sync/heartbeat", headers=agent.headers,
                   json={"recording_sources": sources} if sources else None)
    assert res.status_code == 200, res.text


def states(api, admin):
    items = api.get("/admin/calls", headers=admin.headers, params={"limit": 500}).json()["items"]
    return {c["contact_name"]: c["recording_state"] for c in items}


def ended_ago(minutes, duration=60):
    return NOW - timedelta(minutes=minutes) - timedelta(seconds=duration)


@pytest.mark.parametrize("recording_on, expected_fresh", [(True, "pending"), (False, "no_recording"),
                                                          (None, "no_recording")])
def test_whatsapp_recording_state(api, agent, admin, frozen_clock, recording_on, expected_fresh):
    frozen_clock(NOW)
    heartbeat(api, agent, recording_on)
    wa = {"channel": "whatsapp", "source": "notification", "number": None}
    add_call(agent, "incoming", ended_ago(10), 60, contact_name="fresh", client_key="k1", **wa)
    add_call(agent, "incoming", ended_ago(29), 60, contact_name="almost", client_key="k2", **wa)
    add_call(agent, "outgoing", ended_ago(31), 60, contact_name="old", client_key="k3", **wa)
    add_call(agent, "missed", ended_ago(1, 0), 0, contact_name="missed", client_key="k4", **wa)
    add_call(agent, "outgoing", ended_ago(1, 0), 0, contact_name="unanswered", client_key="k5", **wa)
    add_call(agent, "incoming", ended_ago(1), 60, contact_name="toolarge", client_key="k6",
             status="too_large", **wa)
    rec = add_call(agent, "incoming", ended_ago(300), 60, contact_name="uploaded", client_key="k7", **wa)
    add_recording(rec, "x.m4a")
    add_call(agent, "incoming", ended_ago(5), 60, contact_name="notfound", client_key="k8",
             status="not_found", **wa)

    assert states(api, admin) == {
        "fresh": expected_fresh,
        "almost": expected_fresh,
        "old": "no_recording",
        "missed": "none",
        "unanswered": "none",
        "toolarge": "too_large",
        "uploaded": "uploaded",
        "notfound": "no_recording",
    }


def test_phone_recording_state_is_unchanged(api, agent, admin, frozen_clock):
    frozen_clock(NOW)
    heartbeat(api, agent, False)
    add_call(agent, "incoming", ended_ago(600), 60, contact_name="pending")
    add_call(agent, "missed", ended_ago(5, 0), 0, contact_name="missed")
    add_call(agent, "outgoing", ended_ago(5), 60, contact_name="notfound", status="not_found")
    add_call(agent, "outgoing", ended_ago(5), 60, contact_name="toolarge", status="too_large")
    rec = add_call(agent, "outgoing", ended_ago(5), 60, contact_name="uploaded")
    add_recording(rec, "y.m4a")
    assert states(api, admin) == {"pending": "pending", "missed": "none", "notfound": "not_found",
                                  "toolarge": "too_large", "uploaded": "uploaded"}


# ---------- health coverage counts only expected WhatsApp recordings ----------

def health_row(api, admin, name):
    agents = api.get("/admin/health", headers=admin.headers).json()["agents"]
    return next(a for a in agents if a["name"] == name)


def coverage(h):
    return (h["whatsapp_answered_calls"], h["whatsapp_recordings"], h["whatsapp_missing"],
            h["whatsapp_uploading"], h["whatsapp_coverage"])


def test_whatsapp_health_coverage_counts_only_expected_recordings(api, admin, new_agent, frozen_clock):
    frozen_clock(NOW)
    wa = {"channel": "whatsapp", "source": "notification", "number": None}

    on = new_agent(name="RecordingOn")
    heartbeat(api, on, True)
    add_call(on, "incoming", ended_ago(45), 60, client_key="old-missing", **wa)        # missing
    add_call(on, "outgoing", ended_ago(10), 60, client_key="fresh", **wa)              # uploading
    add_call(on, "missed", ended_ago(45, 0), 0, client_key="missed", **wa)             # none: ignored
    add_call(on, "outgoing", ended_ago(45, 0), 0, client_key="unanswered", **wa)       # none: ignored
    rec = add_call(on, "incoming", ended_ago(90), 60, client_key="recorded", **wa)
    add_recording(rec, "r.m4a")
    # Phone calls on the same agent: unchanged rules (pending older than the grace = missing).
    add_call(on, "incoming", NOW - timedelta(hours=3), 60, created_at=NOW - timedelta(hours=3))
    assert coverage(health_row(api, admin, "RecordingOn")) == (2, 1, 1, 1, 0.5)
    h = health_row(api, admin, "RecordingOn")
    assert (h["answered_calls"], h["recordings"]) == (1, 0)

    off = new_agent(name="RecordingOff")
    heartbeat(api, off, False)
    add_call(off, "incoming", ended_ago(45), 60, client_key="o1", **wa)                # no_recording: ignored
    add_call(off, "incoming", ended_ago(10), 60, client_key="o2", **wa)                # no_recording: ignored
    rec = add_call(off, "incoming", ended_ago(90), 60, client_key="o3", **wa)          # uploaded still counts
    add_recording(rec, "o.m4a")
    assert coverage(health_row(api, admin, "RecordingOff")) == (1, 1, 0, 0, 1.0)

    never = new_agent(name="NeverReported")  # no recording_sources at all: like "off"
    add_call(never, "incoming", ended_ago(45), 60, client_key="x1", **wa)
    assert coverage(health_row(api, admin, "NeverReported")) == (0, 0, 0, 0, None)
