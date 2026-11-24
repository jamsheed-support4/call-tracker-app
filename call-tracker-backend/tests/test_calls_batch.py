"""POST /calls/batch: storage, attribution, idempotency, need_recording."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import models
from app.core import config
from app.db.session import SessionLocal
from conftest import add_call

STARTED = datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc)


def call(cid, direction="outgoing", duration=60, **kw):
    return {
        "client_call_id": cid,
        "phone_number": kw.get("phone_number", "+919800000001"),
        "contact_name": kw.get("contact_name"),
        "direction": direction,
        "started_at": kw.get("started_at", STARTED.isoformat()),
        "duration_sec": duration,
    }


def batch(api, agent, calls, device_id=None, user_id=None):
    return api.post("/calls/batch", headers=agent.headers, json={
        "device_id": device_id or agent.device_id,
        "user_id": user_id or agent.id,
        "calls": calls,
    })


def stored(**filters):
    db = SessionLocal()
    try:
        q = db.query(models.Call)
        for k, v in filters.items():
            q = q.filter(getattr(models.Call, k) == v)
        return q.order_by(models.Call.client_call_id).all()
    finally:
        db.close()


def test_batch_stores_calls(api, agent):
    res = batch(api, agent, [
        call("1", "outgoing", 90, contact_name="Ravi"),
        call("2", "incoming", 0),
        call("3", "missed", 12),
    ])
    assert res.status_code == 200
    assert res.json() == {"received": 3, "need_recording": ["1"], "duplicates_skipped": 0, "need_recording_keys": []}

    rows = stored(user_id=agent.id)
    assert [(r.client_call_id, r.direction, r.duration_sec, r.recording_status) for r in rows] == [
        ("1", "outgoing", 90, "pending"),
        ("2", "incoming", 0, "not_needed"),
        ("3", "missed", 0, "not_needed"),  # ring time dropped
    ]
    r1 = rows[0]
    assert (r1.device_id, r1.phone_number, r1.contact_name, r1.started_at) == (
        agent.device_id, "+919800000001", "Ravi", STARTED)


def test_batch_empty(api, agent):
    res = batch(api, agent, [])
    assert res.status_code == 200
    assert res.json() == {"received": 0, "need_recording": [], "duplicates_skipped": 0, "need_recording_keys": []}


def test_batch_same_call_twice_is_stored_once(api, agent):
    first = batch(api, agent, [call("dup", "outgoing", 30)])
    second = batch(api, agent, [call("dup", "outgoing", 30)])
    assert first.json() == {"received": 1, "need_recording": ["dup"], "duplicates_skipped": 0, "need_recording_keys": []}
    # "received" counts what was sent, not what was new.
    assert second.json() == {"received": 1, "need_recording": ["dup"], "duplicates_skipped": 0, "need_recording_keys": []}
    assert len(stored(client_call_id="dup")) == 1


def test_resend_with_changed_fields_keeps_first_version(api, agent):
    batch(api, agent, [call("x", "outgoing", 30, contact_name="First")])
    batch(api, agent, [call("x", "incoming", 99, contact_name="Second")])
    [row] = stored(client_call_id="x")
    assert (row.direction, row.duration_sec, row.contact_name) == ("outgoing", 30, "First")


def test_same_call_twice_in_one_batch_is_stored_once(api, agent):
    res = batch(api, agent, [call("d", "outgoing", 30), call("d", "outgoing", 30)])
    assert res.json() == {"received": 2, "need_recording": ["d", "d"], "duplicates_skipped": 0, "need_recording_keys": []}
    assert len(stored(client_call_id="d")) == 1


def test_same_client_id_on_different_devices_are_different_calls(api, new_agent):
    a, b = new_agent(), new_agent()
    batch(api, a, [call("7")])
    batch(api, b, [call("7")])
    assert len(stored(client_call_id="7")) == 2


def test_need_recording_skips_uploaded(api, agent, fake_storage):
    batch(api, agent, [call("r1", "outgoing", 30), call("r2", "incoming", 40)])
    up = api.post("/recordings/upload", headers=agent.headers,
                  data={"device_id": agent.device_id, "client_call_id": "r1"},
                  files={"file": ("r1.m4a", b"abc", "audio/mp4")})
    assert up.status_code == 200
    res = batch(api, agent, [call("r1", "outgoing", 30), call("r2", "incoming", 40)])
    assert res.json() == {"received": 2, "need_recording": ["r2"], "duplicates_skipped": 0, "need_recording_keys": []}


def test_user_id_in_body_is_ignored(api, new_agent):
    a, b = new_agent(), new_agent()
    res = batch(api, a, [call("t1")], user_id=b.id)
    assert res.status_code == 200
    [row] = stored(client_call_id="t1")
    assert row.user_id == a.id


def test_case_and_padding_of_no_recording_directions(api, agent):
    res = batch(api, agent, [call("m1", "Missed", 9), call("m2", " rejected ", 9), call("m3", "BLOCKED", 9)])
    assert res.json()["need_recording"] == []
    assert {(r.direction, r.duration_sec, r.recording_status) for r in stored(user_id=agent.id)} == {
        ("Missed", 0, "not_needed"), (" rejected ", 0, "not_needed"), ("BLOCKED", 0, "not_needed"),
    }


def test_voicemail_other_and_unknown_directions_need_no_recording(api, agent):
    sent = [call("v1", "voicemail", 30), call("o1", "Other", 30), call("u1", "answered_elsewhere", 30),
            call("e1", "", 30), call("k1", " Incoming ", 30)]
    res = batch(api, agent, sent)
    assert res.json() == {"received": 5, "need_recording": ["k1"], "duplicates_skipped": 0, "need_recording_keys": []}
    # Not ring time: the duration is kept, only the recording is not wanted.
    assert {(r.client_call_id, r.duration_sec, r.recording_status) for r in stored(user_id=agent.id)} == {
        ("v1", 30, "not_needed"), ("o1", 30, "not_needed"), ("u1", 30, "not_needed"),
        ("e1", 30, "not_needed"), ("k1", 30, "pending"),
    }


def test_resent_voicemail_gains_duration_but_stays_not_needed(api, agent):
    batch(api, agent, [call("v", "voicemail", 0), call("o", "outgoing", 0)])
    res = batch(api, agent, [call("v", "voicemail", 25), call("o", "outgoing", 25)])
    assert res.json()["need_recording"] == ["o"]
    assert {(r.client_call_id, r.duration_sec, r.recording_status) for r in stored(user_id=agent.id)} == {
        ("v", 25, "not_needed"), ("o", 25, "pending"),
    }


def test_resend_does_not_overwrite_stored_voicemail_duration(api, agent):
    batch(api, agent, [call("v", "voicemail", 40)])
    batch(api, agent, [call("v", "voicemail", 10)])
    [row] = stored(client_call_id="v")
    assert (row.duration_sec, row.recording_status) == (40, "not_needed")


def test_old_pending_voicemail_row_is_not_in_need_recording(api, agent):
    # A row stored "pending" before the rule (as in production data).
    add_call(agent, "voicemail", duration=30, status="pending", client_call_id="old-v")
    res = batch(api, agent, [call("old-v", "voicemail", 30)])
    assert res.json()["need_recording"] == []


def test_missing_fields_is_422(api, agent):
    assert api.post("/calls/batch", headers=agent.headers,
                    json={"device_id": agent.device_id, "calls": []}).status_code == 422  # user_id required
    bad = {"client_call_id": "1", "started_at": STARTED.isoformat()}  # no direction
    assert api.post("/calls/batch", headers=agent.headers,
                    json={"device_id": agent.device_id, "user_id": agent.id, "calls": [bad]}).status_code == 422


def test_device_id_of_another_agent_is_403(api, new_agent):
    a, b = new_agent(), new_agent()
    batch(api, b, [call("cross")])  # b's own call with the same client id
    for calls in ([call("cross")], []):
        res = batch(api, a, calls, device_id=b.device_id)
        assert res.status_code == 403
        assert res.json() == {"detail": "This device belongs to another user"}
    [row] = stored(client_call_id="cross")
    assert row.user_id == b.id  # untouched


def test_unknown_device_id_is_404(api, agent):
    for calls in ([call("u1")], []):
        res = batch(api, agent, calls, device_id="00000000-0000-0000-0000-000000000000")
        assert res.status_code == 404
        assert res.json() == {"detail": "Device not found"}
    assert stored(user_id=agent.id) == []


def test_malformed_device_id_is_422(api, agent):
    for device_id in ("not-a-uuid", "", "1234"):
        res = batch(api, agent, [call("u1")], device_id=device_id or " ")
        assert res.status_code == 422
        assert res.json() == {"detail": "device_id must be a valid UUID"}


def test_batch_with_future_and_old_dates(api, agent):
    future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    res = batch(api, agent, [call("f1", started_at=future), call("o1", started_at="2020-01-01T00:00:00+05:30")])
    assert res.status_code == 200
    assert len(stored(user_id=agent.id)) == 2


def test_resend_with_talk_time_asks_for_recording(api, agent):
    assert batch(api, agent, [call("z", "outgoing", 0)]).json() == {
        "received": 1, "need_recording": [], "duplicates_skipped": 0, "need_recording_keys": []}
    assert batch(api, agent, [call("z", "outgoing", 45)]).json() == {
        "received": 1, "need_recording": ["z"], "duplicates_skipped": 0, "need_recording_keys": []}
    [row] = stored(client_call_id="z")
    assert (row.duration_sec, row.recording_status) == (45, "pending")


def test_batch_over_2000_calls_is_422(api, agent):
    res = batch(api, agent, [call(str(i)) for i in range(2001)])
    assert res.status_code == 422
    assert res.json() == {
        "detail": "Too many calls in one batch: send at most 2000 per request"}
    assert stored(user_id=agent.id) == []
    assert batch(api, agent, [call(str(i)) for i in range(2000)]).json()["received"] == 2000


def test_batch_stores_normalised_phone(api, agent):
    res = batch(api, agent, [
        # A minute apart: the same number at the same instant would be one call.
        call("1", phone_number="09995817432"),
        call("2", phone_number="+91 99958 17432", started_at=(STARTED + timedelta(minutes=1)).isoformat()),
        call("3", phone_number="9995817432", started_at=(STARTED + timedelta(minutes=2)).isoformat()),
    ])
    assert res.status_code == 200
    rows = stored(user_id=agent.id)
    assert [(r.phone_number, r.phone_normalized) for r in rows] == [
        ("09995817432", "+919995817432"),
        ("+91 99958 17432", "+919995817432"),
        ("9995817432", "+919995817432"),
    ]


def test_invalid_or_missing_phone_is_stored_with_null_normalised(api, agent):
    res = batch(api, agent, [
        call(str(i), phone_number=number, started_at=(STARTED + timedelta(minutes=i)).isoformat())
        for i, number in enumerate([
            "12345", "abc", None,
            "-1",        # private/withheld number
            "9" * 300,
        ], start=1)
    ])
    assert res.status_code == 200
    assert res.json()["received"] == 5
    rows = stored(user_id=agent.id)
    assert len(rows) == 5
    assert all(r.phone_normalized is None for r in rows)
    assert rows[0].phone_number == "12345"  # raw number kept as sent


def test_normaliser_crash_never_fails_the_sync(api, agent, monkeypatch):
    from app.services import call_service

    def boom(raw):
        raise RuntimeError("bad metadata")

    monkeypatch.setattr(call_service, "normalize_phone", boom)
    res = batch(api, agent, [call("1", phone_number="09995817432")])
    assert res.status_code == 200
    [row] = stored(user_id=agent.id)
    assert (row.phone_number, row.phone_normalized) == ("09995817432", None)


# ---------- same-call guard (reinstalls: same call, new client_call_id) ----------

def at(seconds):
    return (STARTED + timedelta(seconds=seconds)).isoformat()


def test_same_call_with_different_ids_is_stored_once(api, agent):
    first = batch(api, agent, [call("a1", "outgoing", 30)])
    second = batch(api, agent, [call("b7", "outgoing", 30)])
    assert first.json() == {"received": 1, "need_recording": ["a1"], "duplicates_skipped": 0, "need_recording_keys": []}
    assert second.json() == {"received": 1, "need_recording": [], "duplicates_skipped": 1, "need_recording_keys": []}
    assert [r.client_call_id for r in stored(user_id=agent.id)] == ["a1"]


def test_same_call_matches_within_two_seconds_either_way(api, agent):
    batch(api, agent, [call("orig", started_at=at(0))])
    res = batch(api, agent, [
        call("early", started_at=at(-2)),
        call("late", started_at=at(2)),
        call("too-early", started_at=at(-3)),
        call("too-late", started_at=at(3)),
    ])
    assert res.json()["duplicates_skipped"] == 2
    assert [r.client_call_id for r in stored(user_id=agent.id)] == ["orig", "too-early", "too-late"]


def test_same_call_matches_the_last_ten_digits(api, agent):
    batch(api, agent, [call("orig", phone_number="+91 98000 00001")])
    res = batch(api, agent, [call("n1", phone_number="09800000001"), call("n2", phone_number="9800000001")])
    assert res.json()["duplicates_skipped"] == 2
    assert len(stored(user_id=agent.id)) == 1


def test_different_number_or_type_is_a_different_call(api, agent):
    batch(api, agent, [call("orig", "outgoing")])
    res = batch(api, agent, [
        call("other-number", "outgoing", phone_number="+919800000002"),
        call("other-type", "incoming"),
    ])
    assert res.json() == {"received": 2, "need_recording": ["other-number", "other-type"],
                          "duplicates_skipped": 0, "need_recording_keys": []}
    assert len(stored(user_id=agent.id)) == 3


def test_type_compares_ignoring_case_and_padding(api, agent):
    batch(api, agent, [call("orig", "missed", 0)])
    assert batch(api, agent, [call("again", " Missed ", 0)]).json()["duplicates_skipped"] == 1


def test_same_call_twice_in_one_batch_with_different_ids_is_stored_once(api, agent):
    res = batch(api, agent, [call("x1", started_at=at(0)), call("x2", started_at=at(1))])
    assert res.json() == {"received": 2, "need_recording": ["x1"], "duplicates_skipped": 1, "need_recording_keys": []}
    assert [r.client_call_id for r in stored(user_id=agent.id)] == ["x1"]


def test_same_call_guard_is_per_agent(api, new_agent):
    a, b = new_agent(), new_agent()
    batch(api, a, [call("1")])
    assert batch(api, b, [call("9")]).json()["duplicates_skipped"] == 0
    assert len(stored()) == 2


def test_plain_resend_is_not_a_skipped_duplicate(api, agent):
    """The same device resending its own call still gets the ON CONFLICT path:
    not counted, still asked for its recording, and can gain talk time."""
    batch(api, agent, [call("r", "outgoing", 0)])
    res = batch(api, agent, [call("r", "outgoing", 40)])
    assert res.json() == {"received": 1, "need_recording": ["r"], "duplicates_skipped": 0, "need_recording_keys": []}
    [row] = stored(user_id=agent.id)
    assert (row.duration_sec, row.recording_status) == (40, "pending")


# ---------- channels: phone (old and new app) and WhatsApp ----------

def wa(key, direction="incoming", duration=60, **kw):
    c = {
        "channel": "whatsapp",
        "client_key": key,
        "direction": direction,
        "started_at": kw.get("started_at", STARTED.isoformat()),
        "duration_sec": duration,
    }
    c.update({k: v for k, v in kw.items() if k != "started_at"})
    return c


def test_old_app_payload_is_stored_as_before(api, agent):
    # v1.1.x: no channel, a private number, a type outside the usual ones.
    sent = [call("1", "outgoing", 30), call("2", "unknown", 30, phone_number=None)]
    res = batch(api, agent, sent)
    assert res.status_code == 200
    assert res.json() == {"received": 2, "need_recording": ["1"], "duplicates_skipped": 0,
                          "need_recording_keys": []}
    assert [(r.client_call_id, r.channel, r.client_key, r.source, r.phone_number, r.direction)
            for r in stored(user_id=agent.id)] == [
        ("1", "phone", None, None, "+919800000001", "outgoing"),
        ("2", "phone", None, None, None, "unknown"),
    ]


def test_phone_channel_sent_allows_no_number_but_not_unknown(api, agent):
    ok = batch(api, agent, [{**call("1"), "channel": "phone", "phone_number": None}])
    assert ok.status_code == 200
    [row] = stored(user_id=agent.id)
    assert (row.channel, row.phone_number) == ("phone", None)
    for direction in ("unknown", " Unknown "):
        bad = batch(api, agent, [{**call("2", direction), "channel": "phone"}])
        assert bad.status_code == 422
        assert "only allowed for WhatsApp" in bad.text


def test_phone_call_drops_whatsapp_only_fields(api, agent):
    assert batch(api, agent, [{**call("1"), "channel": "phone", "client_key": "k", "source": "cube"}]
                 ).status_code == 200
    [row] = stored(user_id=agent.id)
    assert (row.client_call_id, row.client_key, row.source) == ("1", None, None)


def test_unknown_channel_or_source_is_422(api, agent):
    assert batch(api, agent, [{**call("1"), "channel": "sms"}]).status_code == 422
    assert batch(api, agent, [wa("k", source="dialer")]).status_code == 422


def test_whatsapp_call_needs_client_key(api, agent):
    for key in (None, "", "  "):
        assert batch(api, agent, [wa(key)]).status_code == 422
    assert stored(user_id=agent.id) == []


def test_whatsapp_call_is_stored_under_wa_prefix(api, agent):
    res = batch(api, agent, [wa("abc-1", source="notification", contact_name="Asha",
                                phone_number="918943379345", client_call_id="ignored")])
    assert res.status_code == 200
    assert res.json() == {"received": 1, "need_recording": [], "duplicates_skipped": 0,
                          "need_recording_keys": ["abc-1"]}
    [row] = stored(user_id=agent.id)
    assert (row.client_call_id, row.client_key, row.channel, row.source, row.contact_name,
            row.phone_number, row.phone_normalized, row.recording_status) == (
        "wa:abc-1", "abc-1", "whatsapp", "notification", "Asha",
        "918943379345", "+918943379345", "pending")


def test_whatsapp_number_is_optional_and_bad_numbers_never_fail(api, agent):
    res = batch(api, agent, [wa("a"), wa("b", phone_number="not a number", started_at=at(60))])
    assert res.status_code == 200
    assert [(r.phone_number, r.phone_normalized) for r in stored(user_id=agent.id)] == [
        (None, None), ("not a number", None)]


def test_cube_only_whatsapp_call_with_talk_time_wants_its_recording(api, agent):
    res = batch(api, agent, [wa("c1", "unknown", 45, source="cube")])
    assert res.status_code == 200
    assert res.json() == {"received": 1, "need_recording": [], "duplicates_skipped": 0,
                          "need_recording_keys": ["c1"]}
    [row] = stored(user_id=agent.id)
    assert (row.direction, row.duration_sec, row.recording_status) == ("unknown", 45, "pending")


def test_cube_only_whatsapp_call_rules(api, agent):
    res = batch(api, agent, [
        wa("cube-talk", "unknown", 30, source="cube"),     # wanted
        wa("cube-zero", "unknown", 0, source="cube"),      # under 5 s, matching no call: dropped
        wa("cube-case", " Unknown ", 20, source="cube"),   # direction compared trimmed, any case
        wa("notif-unknown", "unknown", 30, source="notification"),  # not Cube-only
        wa("no-source", "unknown", 30),                    # not Cube-only
        wa("notif-in", "incoming", 30, source="notification"),      # as before: wanted
    ])
    assert res.json()["need_recording_keys"] == ["cube-talk", "cube-case", "notif-in"]
    assert res.json()["need_recording"] == []
    status = {r.client_key: r.recording_status for r in stored(user_id=agent.id)}
    assert status == {
        "cube-talk": "pending", "cube-case": "pending",
        "notif-unknown": "not_needed", "no-source": "not_needed", "notif-in": "pending",
    }


def test_cube_only_call_resent_with_talk_time_becomes_pending(api, agent):
    first = batch(api, agent, [wa("c2", "unknown", 0, source="cube")])
    assert first.json()["need_recording_keys"] == []
    second = batch(api, agent, [wa("c2", "unknown", 40, source="cube")])
    assert second.json()["need_recording_keys"] == ["c2"]
    [row] = stored(user_id=agent.id)
    assert (row.duration_sec, row.recording_status) == (40, "pending")


@pytest.mark.parametrize("store_unconfirmed,status", [(False, "withheld"), (True, "uploaded")])
def test_cube_only_call_is_no_longer_wanted_once_uploaded(api, agent, fake_storage, fake_trim, monkeypatch,
                                                          store_unconfirmed, status):
    # Default: the Cube-only call's audio is withheld (privacy); with
    # STORE_UNCONFIRMED_WHATSAPP_AUDIO it is stored. Either way it isn't asked for again.
    monkeypatch.setattr(config.upload_settings, "store_unconfirmed_whatsapp_audio", store_unconfirmed)
    batch(api, agent, [wa("c3", "unknown", 25, source="cube")])
    res = api.post("/recordings/upload", headers=agent.headers,
                   data={"device_id": agent.device_id, "client_key": "c3"},
                   files={"file": ("rec.m4a", b"audio", "audio/mp4")})
    assert res.status_code == 200
    assert res.json()["status"] == status
    resend = batch(api, agent, [wa("c3", "unknown", 25, source="cube")])
    assert resend.json()["need_recording_keys"] == []
    [row] = stored(user_id=agent.id)
    assert row.recording_status == status


def test_whatsapp_missed_call_has_no_talk_time(api, agent):
    batch(api, agent, [wa("m", "missed", 12)])
    [row] = stored(user_id=agent.id)
    assert (row.duration_sec, row.recording_status) == (0, "not_needed")


def test_whatsapp_dedupe_by_client_key(api, agent):
    first = batch(api, agent, [wa("k1", contact_name="First"), wa("k1", contact_name="Twice")])
    again = batch(api, agent, [wa("k1", contact_name="Resent", started_at=at(300))])
    assert first.status_code == again.status_code == 200
    [row] = stored(user_id=agent.id)
    assert (row.client_key, row.contact_name) == ("k1", "First")  # first version kept
    assert again.json()["duplicates_skipped"] == 0  # a plain resend, not a skipped duplicate


def test_same_client_key_on_different_devices_are_different_calls(api, new_agent):
    a, b = new_agent(), new_agent()
    batch(api, a, [wa("shared")])
    batch(api, b, [wa("shared")])
    assert len(stored(client_key="shared")) == 2


def test_whatsapp_resent_with_talk_time_asks_for_recording(api, agent):
    # The notification can arrive before the call ends: synced with 0 s first.
    first = batch(api, agent, [wa("late", "outgoing", 0)])
    assert first.json()["need_recording_keys"] == []
    again = batch(api, agent, [wa("late", "outgoing", 95)])
    assert again.json()["need_recording_keys"] == ["late"]
    [row] = stored(user_id=agent.id)
    assert (row.duration_sec, row.recording_status) == (95, "pending")


def test_same_call_guard_skips_whatsapp(api, agent):
    # Two WhatsApp calls with no number and the same type a second apart are
    # different calls (different client_keys)...
    res = batch(api, agent, [wa("w1", "missed", 0), wa("w2", "missed", 0, started_at=at(1))])
    assert res.json()["duplicates_skipped"] == 0
    # ...and a phone call with the same number, type and time as a WhatsApp
    # call is not the same call, in either order.
    batch(api, agent, [wa("w3", phone_number="+919800000001", started_at=at(100))])
    res = batch(api, agent, [call("p1", "incoming", started_at=at(100))])
    assert res.json()["duplicates_skipped"] == 0
    batch(api, agent, [call("p2", "outgoing", started_at=at(200))])
    res = batch(api, agent, [wa("w4", "outgoing", phone_number="+919800000001", started_at=at(200))])
    assert res.json()["duplicates_skipped"] == 0
    assert len(stored(user_id=agent.id)) == 6


def test_mixed_batch_splits_need_recording_by_channel(api, agent):
    res = batch(api, agent, [call("p1", "incoming", 30, started_at=at(0)), wa("w1", "outgoing", 30),
                             call("p2", "outgoing", 30, started_at=at(60)), wa("w2", "incoming", 30)])
    assert res.json()["need_recording"] == ["p1", "p2"]
    assert res.json()["need_recording_keys"] == ["w1", "w2"]


def test_long_contact_name_is_cut_not_rejected(api, agent):
    res = batch(api, agent, [call("1", contact_name="x" * 300), wa("k", contact_name="y" * 256)])
    assert res.status_code == 200
    assert sorted(len(r.contact_name) for r in stored(user_id=agent.id)) == [255, 255]


# ---------- WhatsApp client_key guard across the agent's devices ----------

def pair_again(api, agent):
    """The agent pairs another phone, as after a reinstall: a new device row
    (the old one stays, with its calls). Returns a namespace like `agent`."""
    body = api.post("/devices/connect", json={"connect_code": agent.connect_code}).json()
    return SimpleNamespace(id=agent.id, device_id=body["device_id"],
                           headers={"Authorization": f"Bearer {body['access_token']}"})


def test_reinstalled_phone_resending_whatsapp_call_is_skipped(api, agent):
    first = batch(api, agent, [wa("k1", contact_name="First")])
    assert first.json()["need_recording_keys"] == ["k1"]
    new = pair_again(api, agent)
    # Same client_key, a different start time (the reinstall re-read it): still the same call.
    res = batch(api, new, [wa("k1", contact_name="Again", started_at=at(30)), wa("k2", started_at=at(600))])
    assert res.status_code == 200
    assert res.json() == {"received": 2, "need_recording": [], "duplicates_skipped": 1,
                          "need_recording_keys": ["k2"]}
    rows = stored(user_id=agent.id, channel="whatsapp")
    assert [(r.client_key, r.device_id, r.contact_name) for r in rows] == [
        ("k1", agent.device_id, "First"), ("k2", new.device_id, None)]


def test_whatsapp_key_guard_checks_every_older_device(api, agent):
    batch(api, agent, [wa("k1")])
    second = pair_again(api, agent)
    batch(api, second, [wa("k2")])
    third = pair_again(api, agent)
    res = batch(api, third, [wa("k1"), wa("k2"), wa("k3")])
    assert res.json()["duplicates_skipped"] == 2
    assert res.json()["need_recording_keys"] == ["k3"]
    assert sorted(r.client_key for r in stored(user_id=agent.id)) == ["k1", "k2", "k3"]


def test_whatsapp_key_guard_resent_twice_on_new_device(api, agent):
    batch(api, agent, [wa("k1")])
    new = pair_again(api, agent)
    for _ in range(2):
        res = batch(api, new, [wa("k1")])
        assert res.json()["duplicates_skipped"] == 1
    assert len(stored(user_id=agent.id)) == 1


def test_whatsapp_key_guard_is_per_agent(api, new_agent):
    a, b = new_agent(), new_agent()
    batch(api, a, [wa("shared")])
    res = batch(api, b, [wa("shared")])
    assert res.json()["duplicates_skipped"] == 0
    assert len(stored(client_key="shared")) == 2


def test_whatsapp_key_guard_ignores_phone_calls(api, agent):
    # A phone call on the old device whose client_call_id looks like the key
    # is not a WhatsApp call: the WhatsApp call is stored.
    batch(api, agent, [call("k1")])
    new = pair_again(api, agent)
    res = batch(api, new, [wa("k1", started_at=at(900))])
    assert res.json()["duplicates_skipped"] == 0
    assert [r.channel for r in stored(user_id=agent.id)] == ["phone", "whatsapp"]
