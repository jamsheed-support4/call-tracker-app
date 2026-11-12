"""POST /calls/batch: storage, attribution, idempotency, need_recording."""
from datetime import datetime, timedelta, timezone

from app import models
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
    assert res.json() == {"received": 3, "need_recording": ["1"], "duplicates_skipped": 0}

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
    assert res.json() == {"received": 0, "need_recording": [], "duplicates_skipped": 0}


def test_batch_same_call_twice_is_stored_once(api, agent):
    first = batch(api, agent, [call("dup", "outgoing", 30)])
    second = batch(api, agent, [call("dup", "outgoing", 30)])
    assert first.json() == {"received": 1, "need_recording": ["dup"], "duplicates_skipped": 0}
    # "received" counts what was sent, not what was new.
    assert second.json() == {"received": 1, "need_recording": ["dup"], "duplicates_skipped": 0}
    assert len(stored(client_call_id="dup")) == 1


def test_resend_with_changed_fields_keeps_first_version(api, agent):
    batch(api, agent, [call("x", "outgoing", 30, contact_name="First")])
    batch(api, agent, [call("x", "incoming", 99, contact_name="Second")])
    [row] = stored(client_call_id="x")
    assert (row.direction, row.duration_sec, row.contact_name) == ("outgoing", 30, "First")


def test_same_call_twice_in_one_batch_is_stored_once(api, agent):
    res = batch(api, agent, [call("d", "outgoing", 30), call("d", "outgoing", 30)])
    assert res.json() == {"received": 2, "need_recording": ["d", "d"], "duplicates_skipped": 0}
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
    assert res.json() == {"received": 2, "need_recording": ["r2"], "duplicates_skipped": 0}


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
    assert res.json() == {"received": 5, "need_recording": ["k1"], "duplicates_skipped": 0}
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
        "received": 1, "need_recording": [], "duplicates_skipped": 0}
    assert batch(api, agent, [call("z", "outgoing", 45)]).json() == {
        "received": 1, "need_recording": ["z"], "duplicates_skipped": 0}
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
    assert first.json() == {"received": 1, "need_recording": ["a1"], "duplicates_skipped": 0}
    assert second.json() == {"received": 1, "need_recording": [], "duplicates_skipped": 1}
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
                          "duplicates_skipped": 0}
    assert len(stored(user_id=agent.id)) == 3


def test_type_compares_ignoring_case_and_padding(api, agent):
    batch(api, agent, [call("orig", "missed", 0)])
    assert batch(api, agent, [call("again", " Missed ", 0)]).json()["duplicates_skipped"] == 1


def test_same_call_twice_in_one_batch_with_different_ids_is_stored_once(api, agent):
    res = batch(api, agent, [call("x1", started_at=at(0)), call("x2", started_at=at(1))])
    assert res.json() == {"received": 2, "need_recording": ["x1"], "duplicates_skipped": 1}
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
    assert res.json() == {"received": 1, "need_recording": ["r"], "duplicates_skipped": 0}
    [row] = stored(user_id=agent.id)
    assert (row.duration_sec, row.recording_status) == (40, "pending")
