"""POST /devices/connect, POST /devices/register, POST /sync/heartbeat,
and "newest device wins"."""
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from jose import jwt

from app import models
from app.core.security import ALGORITHM, SECRET_KEY
from app.db.session import SessionLocal
from conftest import PASSWORD, bearer, legacy_agent_token, set_active

CODE_RE = re.compile(r"^DIAL-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{4}(-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{4}){2}$")
INVALID = {"detail": "Invalid or inactive connect code"}
STALE_DEVICE = {"detail": "This device is no longer the active device for this account"}


def connect(api, code, device=None):
    body = {"connect_code": code}
    if device is not None:
        body["device"] = device
    return api.post("/devices/connect", json=body)


def device_row(device_id):
    db = SessionLocal()
    try:
        return db.get(models.Device, device_id)
    finally:
        db.close()


def user_row(user_id):
    db = SessionLocal()
    try:
        return db.get(models.User, user_id)
    finally:
        db.close()


# ---------- connect code ----------

def test_connect_valid_code(api, make_user):
    a = make_user(role="agent", name="Asha")
    assert CODE_RE.match(a.connect_code)
    res = connect(api, a.connect_code, {"brand": "xiaomi", "model": "Redmi 12",
                                         "android_version": "13", "tracked_sim_id": "sim-1"})
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"access_token", "token_type", "user", "device_id", "resume_from"}
    assert body["resume_from"] is None  # a new agent: no calls yet
    assert body["token_type"] == "bearer"
    assert body["user"] == {"id": a.id, "name": "Asha", "email": a.email, "role": "agent"}

    claims = jwt.decode(body["access_token"], SECRET_KEY, algorithms=[ALGORITHM])
    assert set(claims) == {"sub", "role", "did", "dsn"}  # no "exp": never expires
    assert claims["sub"] == a.id and claims["did"] == body["device_id"]

    dev = device_row(body["device_id"])
    assert (dev.user_id, dev.brand, dev.model, dev.android_version, dev.tracked_sim_id) == (
        a.id, "xiaomi", "Redmi 12", "13", "sim-1")
    assert dev.session_token == claims["dsn"]
    assert user_row(a.id).current_device_id == body["device_id"]

    # The token works.
    assert api.get("/recordings/pending", headers=bearer(body["access_token"])).status_code == 200


def test_connect_without_device_info(api, make_user):
    a = make_user(role="agent")
    res = connect(api, a.connect_code)
    assert res.status_code == 200
    dev = device_row(res.json()["device_id"])
    assert (dev.brand, dev.model, dev.android_version) == (None, None, None)


def test_connect_code_typing_is_forgiving(api, make_user):
    a = make_user(role="agent")
    sloppy = " " + a.connect_code.lower().replace("-", " ") + " "
    assert connect(api, sloppy).status_code == 200
    assert connect(api, a.connect_code.replace("-", "")).status_code == 200


def test_connect_invalid_code(api, make_user):
    make_user(role="agent")
    for code in ("DIAL-2222-3333-4444", "", "garbage"):
        res = connect(api, code)
        assert res.status_code == 401
        assert res.json() == INVALID


def test_connect_missing_code_is_422(api):
    assert api.post("/devices/connect", json={}).status_code == 422


def test_connect_disabled_agent_same_error_as_unknown(api, make_user):
    a = make_user(role="agent", is_active=False)
    res = connect(api, a.connect_code)
    assert res.status_code == 401
    assert res.json() == INVALID


def test_connect_rate_limited_after_twenty_failures(api, make_user):
    a = make_user(role="agent")
    for _ in range(20):
        assert connect(api, "DIAL-2222-3333-4444").status_code == 401
    res = connect(api, a.connect_code)  # even the right code
    assert res.status_code == 429
    assert res.json() == {"detail": "Too many failed attempts. Please try again in a few minutes."}
    assert res.headers["Retry-After"] == "900"


def test_connect_not_limited_before_twenty_failures(api, make_user):
    a = make_user(role="agent")
    for _ in range(19):
        assert connect(api, "DIAL-2222-3333-4444").status_code == 401
    assert connect(api, a.connect_code).status_code == 200


def test_disabled_agent_attempts_count_toward_throttle(api, make_user):
    off = make_user(role="agent", is_active=False)
    on = make_user(role="agent")
    for _ in range(20):
        connect(api, off.connect_code)
    assert connect(api, on.connect_code).status_code == 429


def test_regenerate_code_old_stops_new_works_old_token_kept(api, admin, new_agent):
    a = new_agent()
    old_code = a.connect_code
    res = api.post(f"/admin/agents/{a.id}/regenerate-code", headers=admin.headers)
    assert res.status_code == 200
    new_code = res.json()["connect_code"]
    assert new_code != old_code and CODE_RE.match(new_code)

    assert connect(api, old_code).json() == INVALID
    # The phone paired before regeneration keeps working (documented behaviour)...
    assert api.get("/recordings/pending", headers=a.headers).status_code == 200
    # ...until the new code pairs a phone: then newest device wins.
    assert connect(api, new_code).status_code == 200
    assert api.get("/recordings/pending", headers=a.headers).json() == STALE_DEVICE


# ---------- newest device wins ----------

def test_newest_device_wins(api, make_user):
    a = make_user(role="agent")
    old = connect(api, a.connect_code, {"model": "Old phone"}).json()
    new = connect(api, a.connect_code, {"model": "New phone"}).json()

    # A new device row per pairing; the old row stays, deactivated.
    assert old["device_id"] != new["device_id"]
    assert device_row(old["device_id"]).model == "Old phone"
    assert device_row(old["device_id"]).deactivated_at is not None
    assert device_row(new["device_id"]).model == "New phone"
    assert device_row(new["device_id"]).deactivated_at is None
    assert user_row(a.id).current_device_id == new["device_id"]

    res = api.get("/recordings/pending", headers=bearer(old["access_token"]))
    assert res.status_code == 401
    assert res.json() == STALE_DEVICE
    assert res.headers["WWW-Authenticate"] == "Bearer"
    assert api.get("/recordings/pending", headers=bearer(new["access_token"])).status_code == 200


def test_stale_device_token_rejected_on_every_agent_endpoint(api, make_user):
    a = make_user(role="agent")
    old = bearer(connect(api, a.connect_code).json()["access_token"])
    connect(api, a.connect_code)
    for method, path in [("POST", "/devices/register"), ("POST", "/calls/batch"),
                         ("POST", "/sync/heartbeat"), ("POST", "/recordings/upload"),
                         ("GET", "/recordings/pending")]:
        res = api.request(method, path, headers=old)
        assert res.status_code == 401, path
        assert res.json() == STALE_DEVICE, path


def test_token_for_other_device_id_is_rejected(api, make_user):
    a = make_user(role="agent")
    body = connect(api, a.connect_code).json()
    claims = jwt.decode(body["access_token"], SECRET_KEY, algorithms=[ALGORITHM])
    forged = jwt.encode({**claims, "did": "00000000-0000-0000-0000-000000000000"},
                        SECRET_KEY, algorithm=ALGORITHM)
    res = api.get("/recordings/pending", headers=bearer(forged))
    assert res.status_code == 401
    assert res.json() == STALE_DEVICE


def test_agents_get_tokens_only_by_connect_code(api, make_user):
    a = make_user(role="agent")
    res = api.post("/auth/login", data={"username": a.email, "password": PASSWORD})
    assert res.status_code == 401
    assert "access_token" not in res.json()


def test_legacy_password_token_survives_new_pairing(api, make_user):
    # KNOWN LIMITATION (pinned): tokens issued by agent password login before it
    # was removed carry no device claims, so pairing a new phone doesn't cut them
    # off. Disabling the agent still does.
    a = make_user(role="agent")
    old = bearer(legacy_agent_token(a.id))
    connect(api, a.connect_code)
    assert api.get("/recordings/pending", headers=old).status_code == 200
    set_active(a.id, False)
    assert api.get("/recordings/pending", headers=old).status_code == 401


def test_disabled_agent_device_token_rejected_as_invalid(api, new_agent):
    a = new_agent()
    set_active(a.id, False)
    res = api.get("/recordings/pending", headers=a.headers)
    assert res.status_code == 401
    assert res.json() == {"detail": "Invalid or expired token"}


# ---------- one active device per agent: sync after a re-pair ----------

T1 = datetime(2026, 10, 1, 10, 0, tzinfo=timezone.utc)
T2 = datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)


def call(cid, started_at, duration=60, direction="outgoing"):
    return {"client_call_id": cid, "direction": direction, "duration_sec": duration,
            "started_at": started_at.isoformat(), "phone_number": "+919800000001"}


def batch(api, headers, device_id, calls):
    return api.post("/calls/batch", headers=headers,
                    json={"device_id": device_id, "user_id": "ignored", "calls": calls})


def calls_on(device_id):
    db = SessionLocal()
    try:
        return sorted((c.client_call_id, c.started_at) for c in
                      db.query(models.Call).filter(models.Call.device_id == device_id))
    finally:
        db.close()


@pytest.fixture
def repaired(api, make_user):
    """An agent whose first phone synced call "500" (at T1), then re-paired."""
    a = make_user(role="agent")
    old = connect(api, a.connect_code).json()
    assert batch(api, bearer(old["access_token"]), old["device_id"], [call("500", T1)]).status_code == 200
    new = connect(api, a.connect_code).json()
    return SimpleNamespace(
        agent=a, old_id=old["device_id"], old=bearer(old["access_token"]),
        new_id=new["device_id"], new=bearer(new["access_token"]))


def test_batch_to_deactivated_device_is_401(api, repaired):
    r = repaired
    # The new phone's token naming the old row, and a token without device
    # claims (old app versions) doing the same: both get "re-pair".
    for headers in (r.new, bearer(legacy_agent_token(r.agent.id))):
        for calls in ([call("777", T2)], []):
            res = batch(api, headers, r.old_id, calls)
            assert res.status_code == 401
            assert res.json() == STALE_DEVICE
            assert res.headers["WWW-Authenticate"] == "Bearer"
    assert calls_on(r.old_id) == [("500", T1)]


def test_resend_guard_skips_call_already_stored_on_old_row(api, repaired):
    r = repaired
    res = batch(api, r.new, r.new_id, [
        call("500", T1),   # the same phone resending a call it sent before the re-pair
        call("500", T2),   # a different phone's call that reuses the id: genuinely new
        call("501", T2 + timedelta(minutes=5)),   # new
    ])
    assert res.status_code == 200
    assert res.json() == {"received": 3, "need_recording": ["500", "501"], "duplicates_skipped": 1, "need_recording_keys": []}
    assert calls_on(r.new_id) == [("500", T2), ("501", T2 + timedelta(minutes=5))]
    assert calls_on(r.old_id) == [("500", T1)]


def test_resend_guard_matches_the_same_instant_in_any_offset(api, repaired):
    r = repaired
    same_time_in_ist = T1.astimezone(timezone(timedelta(hours=5, minutes=30)))
    res = batch(api, r.new, r.new_id, [call("500", same_time_in_ist)])
    assert res.json() == {"received": 1, "need_recording": [], "duplicates_skipped": 1, "need_recording_keys": []}
    assert calls_on(r.new_id) == []


def test_resend_guard_is_per_user(api, repaired, make_user):
    other = make_user(role="agent")
    o = connect(api, other.connect_code).json()
    res = batch(api, bearer(o["access_token"]), o["device_id"], [call("500", T1)])
    assert res.json()["need_recording"] == ["500"]
    assert calls_on(o["device_id"]) == [("500", T1)]


def test_pending_lists_only_the_active_device(api, make_user):
    a = make_user(role="agent")
    now = datetime.now(timezone.utc)
    old = connect(api, a.connect_code).json()
    batch(api, bearer(old["access_token"]), old["device_id"], [call("old-1", now - timedelta(hours=2))])
    new = connect(api, a.connect_code).json()
    batch(api, bearer(new["access_token"]), new["device_id"], [call("new-1", now - timedelta(hours=1))])

    res = api.get("/recordings/pending", headers=bearer(new["access_token"]))
    assert res.status_code == 200
    assert [c["client_call_id"] for c in res.json()] == ["new-1"]
    # A token without device claims sees the active device's calls too.
    res = api.get("/recordings/pending", headers=bearer(legacy_agent_token(a.id)))
    assert [c["client_call_id"] for c in res.json()] == ["new-1"]


def test_upload_for_call_on_old_row_still_works(api, repaired, fake_storage):
    r = repaired
    res = api.post("/recordings/upload", headers=r.new,
                   data={"device_id": r.old_id, "client_call_id": "500"},
                   files={"file": ("rec.m4a", b"audio", "audio/mp4")})
    assert res.status_code == 200
    assert res.json() == {"status": "uploaded", "size_bytes": 5}
    db = SessionLocal()
    try:
        c = db.query(models.Call).filter(models.Call.device_id == r.old_id).one()
        assert c.recording_status == "uploaded"
        assert fake_storage.files == {f"{c.id}.m4a": (b"audio", "audio/mp4")}
    finally:
        db.close()


def test_heartbeat_after_repair_stamps_only_the_new_device(api, repaired):
    r = repaired
    old_stamp = device_row(r.old_id).last_synced_at  # from its own batch, while it was active
    res = api.post("/sync/heartbeat", headers=r.new)
    assert res.json()["status"] == "ok"
    assert device_row(r.new_id).last_synced_at is not None
    assert device_row(r.old_id).last_synced_at == old_stamp


# ---------- /devices/register ----------

def test_register_creates_device_then_reuses_it(api, make_user):
    a = make_user(role="agent")
    token = legacy_agent_token(a.id)
    h = bearer(token)

    res = api.post("/devices/register", headers=h, json={"brand": "samsung", "model": "A15"})
    assert res.status_code == 200
    assert set(res.json()) == {"device_id"}
    device_id = res.json()["device_id"]
    assert user_row(a.id).current_device_id == device_id
    dev = device_row(device_id)
    assert (dev.brand, dev.model, dev.session_token) == ("samsung", "A15", None)

    # Second call: same row; only supplied fields change.
    res = api.post("/devices/register", headers=h, json={"android_version": "14"})
    assert res.json() == {"device_id": device_id}
    dev = device_row(device_id)
    assert (dev.brand, dev.model, dev.android_version) == ("samsung", "A15", "14")


def test_register_keeps_paired_token_valid(api, new_agent):
    a = new_agent()
    session_before = device_row(a.device_id).session_token
    res = api.post("/devices/register", headers=a.headers, json={"model": "Renamed"})
    assert res.json() == {"device_id": a.device_id}
    assert device_row(a.device_id).session_token == session_before
    assert api.get("/recordings/pending", headers=a.headers).status_code == 200


def test_register_empty_body_is_422(api, agent):
    assert api.post("/devices/register", headers=agent.headers).status_code == 422
    assert api.post("/devices/register", headers=agent.headers, json={}).status_code == 200


# ---------- /sync/heartbeat ----------

def test_heartbeat_updates_device(api, agent):
    before = datetime.now(timezone.utc)
    res = api.post("/sync/heartbeat", headers=agent.headers)
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"status", "synced_at"}
    assert body["status"] == "ok"
    synced = datetime.fromisoformat(body["synced_at"])
    assert synced.utcoffset().total_seconds() == 5.5 * 3600  # India time
    assert before <= synced <= datetime.now(timezone.utc)
    assert device_row(agent.device_id).last_synced_at == synced


def test_heartbeat_without_device(api, make_user):
    a = make_user(role="agent")
    token = legacy_agent_token(a.id)
    res = api.post("/sync/heartbeat", headers=bearer(token))
    assert res.status_code == 200
    assert res.json() == {"status": "no_device", "synced_at": None}


# ---------- resume after reconnect ----------

def synced_agent(api, make_user, *started):
    """An agent whose phone has synced one outgoing call at each of started."""
    a = make_user(role="agent")
    first = connect(api, a.connect_code).json()
    calls = [call(f"c{i}", t) for i, t in enumerate(started)]
    res = batch(api, bearer(first["access_token"]), first["device_id"], calls)
    assert res.status_code == 200 and res.json()["duplicates_skipped"] == 0
    return a


def resume_from(body):
    value = body["resume_from"]
    t = datetime.fromisoformat(value)
    assert t.tzinfo is not None, value  # always an ISO time with an offset
    return t


def test_connect_resumes_from_the_latest_call(api, make_user):
    now = datetime.now(timezone.utc)
    latest = now - timedelta(days=3, hours=2)
    a = synced_agent(api, make_user, now - timedelta(days=10), latest, now - timedelta(days=5))
    body = connect(api, a.connect_code).json()
    assert resume_from(body) == latest
    assert body["resume_from"].endswith("+05:30")  # IST, like the other agent endpoints


def test_connect_resumes_at_most_30_days_back(api, make_user):
    a = synced_agent(api, make_user, datetime.now(timezone.utc) - timedelta(days=60))
    before = datetime.now(timezone.utc)
    body = connect(api, a.connect_code).json()
    after = datetime.now(timezone.utc)
    assert before - timedelta(days=30) <= resume_from(body) <= after - timedelta(days=30)


def test_connect_never_resumes_from_the_future(api, make_user):
    # A phone whose clock ran ahead synced a call "tomorrow".
    a = synced_agent(api, make_user, datetime.now(timezone.utc) + timedelta(days=1))
    before = datetime.now(timezone.utc)
    body = connect(api, a.connect_code).json()
    assert before <= resume_from(body) <= datetime.now(timezone.utc)


def test_connect_for_new_agent_has_null_resume_from(api, make_user):
    a = make_user(role="agent")
    assert connect(api, a.connect_code).json()["resume_from"] is None
    # Pairing again changes nothing while there are still no calls.
    assert connect(api, a.connect_code).json()["resume_from"] is None


def test_resume_from_is_per_agent(api, make_user):
    synced_agent(api, make_user, datetime.now(timezone.utc) - timedelta(days=1))
    other = make_user(role="agent")
    assert connect(api, other.connect_code).json()["resume_from"] is None


def test_reinstalled_phone_resending_with_new_ids_is_stored_once(api, repaired):
    """After a reinstall the call log ids start over: the old phone's call "500"
    comes back as "1", a second off. The same-call guard skips it."""
    r = repaired
    res = batch(api, r.new, r.new_id, [call("1", T1 + timedelta(seconds=1)), call("2", T2)])
    assert res.json() == {"received": 2, "need_recording": ["2"], "duplicates_skipped": 1, "need_recording_keys": []}
    assert calls_on(r.new_id) == [("2", T2)]
    assert calls_on(r.old_id) == [("500", T1)]


# ---------- recording_sources (heartbeat / connect) ----------

SOURCES = {"phone_calls": "cube", "whatsapp_tracking": True, "whatsapp_recording": False,
           "notification_access": True}


@pytest.fixture
def paired(api, make_user):
    a = make_user(role="agent")
    body = connect(api, a.connect_code).json()
    return SimpleNamespace(agent=a, device_id=body["device_id"], headers=bearer(body["access_token"]))


@pytest.mark.parametrize("kwargs", [
    {},                                                               # no body at all
    {"content": b"", "headers": {"Content-Type": "application/json"}},  # empty JSON body
    {"json": {}},
    {"json": {"recording_sources": None}},
])
def test_heartbeat_without_sources_works_as_before(api, paired, kwargs):
    headers = {**paired.headers, **kwargs.pop("headers", {})}
    res = api.post("/sync/heartbeat", headers=headers, **kwargs)
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    row = device_row(paired.device_id)
    assert row.last_synced_at is not None
    assert row.recording_sources is None


def test_heartbeat_stores_sources_and_keeps_them_when_not_resent(api, paired):
    assert api.post("/sync/heartbeat", headers=paired.headers,
                    json={"recording_sources": SOURCES}).status_code == 200
    assert device_row(paired.device_id).recording_sources == SOURCES
    api.post("/sync/heartbeat", headers=paired.headers)  # nothing reported: kept
    assert device_row(paired.device_id).recording_sources == SOURCES
    api.post("/sync/heartbeat", headers=paired.headers,
             json={"recording_sources": {"phone_calls": "dialer"}})  # partial report replaces
    assert device_row(paired.device_id).recording_sources == {"phone_calls": "dialer"}


@pytest.mark.parametrize("bad", [
    {"phone_calls": "truecaller"}, {"whatsapp_tracking": "maybe"}, "cube", ["dialer"], 42,
    {"whatsapp_tracking": True, "whatsapp_notifications_suspect": "maybe"},
    {"whatsapp_notifications_suspect": [True]},
])
def test_heartbeat_with_bad_sources_is_accepted_and_keeps_stored(api, paired, bad, caplog):
    api.post("/sync/heartbeat", headers=paired.headers, json={"recording_sources": SOURCES})
    before = device_row(paired.device_id).last_synced_at
    with caplog.at_level("WARNING"):
        res = api.post("/sync/heartbeat", headers=paired.headers, json={"recording_sources": bad})
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    row = device_row(paired.device_id)
    assert row.last_synced_at > before            # still counts as a live phone
    assert row.recording_sources == SOURCES       # the bad report is ignored
    assert "Ignoring invalid recording_sources" in caplog.text


def test_connect_with_bad_sources_still_pairs(api, make_user):
    a = make_user(role="agent")
    res = connect(api, a.connect_code, device={"brand": "samsung", "recording_sources": {"phone_calls": "x"}})
    assert res.status_code == 200
    row = device_row(res.json()["device_id"])
    assert (row.brand, row.recording_sources) == ("samsung", None)


def test_connect_stores_sources(api, make_user):
    a = make_user(role="agent")
    body = connect(api, a.connect_code, device={"brand": "samsung", "recording_sources": SOURCES}).json()
    row = device_row(body["device_id"])
    assert (row.brand, row.recording_sources) == ("samsung", SOURCES)
    plain = connect(api, a.connect_code, device={"brand": "xiaomi"}).json()
    assert device_row(plain["device_id"]).recording_sources is None  # a new pairing starts fresh


def test_register_stores_sources_only_when_sent(api, make_user):
    a = make_user(role="agent")
    h = bearer(legacy_agent_token(a.id))
    first = api.post("/devices/register", headers=h,
                     json={"brand": "samsung", "recording_sources": SOURCES}).json()["device_id"]
    again = api.post("/devices/register", headers=h, json={"model": "A52"}).json()["device_id"]
    assert first == again
    assert device_row(first).recording_sources == SOURCES


# ---------- whatsapp_notifications_suspect ----------

SUSPECT = {**SOURCES, "whatsapp_notifications_suspect": True}


@pytest.mark.parametrize("value", [True, False])
def test_heartbeat_stores_notifications_suspect(api, paired, value):
    sources = {**SOURCES, "whatsapp_notifications_suspect": value}
    assert api.post("/sync/heartbeat", headers=paired.headers,
                    json={"recording_sources": sources}).status_code == 200
    assert device_row(paired.device_id).recording_sources == sources


def test_heartbeat_without_suspect_leaves_it_out(api, paired):
    """An older app that doesn't know the field: stored as before, no key."""
    api.post("/sync/heartbeat", headers=paired.headers, json={"recording_sources": SUSPECT})
    api.post("/sync/heartbeat", headers=paired.headers, json={"recording_sources": SOURCES})
    stored = device_row(paired.device_id).recording_sources
    assert stored == SOURCES
    assert "whatsapp_notifications_suspect" not in stored


def test_connect_and_register_store_notifications_suspect(api, make_user):
    a = make_user(role="agent")
    body = connect(api, a.connect_code, device={"brand": "samsung", "recording_sources": SUSPECT}).json()
    assert device_row(body["device_id"]).recording_sources == SUSPECT

    b = make_user(role="agent")
    dev = api.post("/devices/register", headers=bearer(legacy_agent_token(b.id)),
                   json={"brand": "samsung", "recording_sources": SUSPECT}).json()["device_id"]
    assert device_row(dev).recording_sources == SUSPECT


def test_connect_with_bad_suspect_still_pairs(api, make_user):
    a = make_user(role="agent")
    res = connect(api, a.connect_code, device={
        "brand": "samsung", "recording_sources": {**SOURCES, "whatsapp_notifications_suspect": "maybe"}})
    assert res.status_code == 200
    row = device_row(res.json()["device_id"])
    assert (row.brand, row.recording_sources) == ("samsung", None)
