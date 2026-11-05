"""POST /devices/connect, POST /devices/register, POST /sync/heartbeat,
and "newest device wins"."""
import re
from datetime import datetime, timezone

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
    assert set(body) == {"access_token", "token_type", "user", "device_id"}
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

    # One device row per user: the row is reused, its session rotated.
    assert old["device_id"] == new["device_id"]
    assert device_row(new["device_id"]).model == "New phone"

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
