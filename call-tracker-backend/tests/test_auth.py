"""POST /auth/login, the login throttle, token claims, GET /, and the auth gate
(get_current_user / require_admin) on every protected endpoint."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from jose import jwt

from app.core.security import ALGORITHM, SECRET_KEY, create_token
from conftest import PASSWORD, bearer, set_active

FAKE_ID = str(uuid.uuid4())

ADMIN_ENDPOINTS = [
    ("GET", "/admin/agents"),
    ("POST", "/admin/agents"),
    ("PUT", f"/admin/agents/{FAKE_ID}"),
    ("POST", f"/admin/agents/{FAKE_ID}/regenerate-code"),
    ("DELETE", f"/admin/agents/{FAKE_ID}"),
    ("POST", "/admin/change-password"),
    ("GET", "/admin/calls"),
    ("GET", "/admin/calls/export"),
    ("GET", f"/admin/calls/{FAKE_ID}/recording"),
    ("GET", "/admin/stats"),
    ("GET", "/admin/stats/summary"),
    ("GET", "/admin/stats/missed-callbacks"),
    ("GET", "/admin/health"),
]

AGENT_ENDPOINTS = [
    ("POST", "/devices/register"),
    ("POST", "/calls/batch"),
    ("POST", "/sync/heartbeat"),
    ("POST", "/recordings/upload"),
    ("GET", "/recordings/pending"),
]


def login(api, email, password, ip=None):
    headers = {"X-Forwarded-For": ip} if ip else {}
    return api.post("/auth/login", data={"username": email, "password": password}, headers=headers)


def claims(token):
    return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])


# ---------- GET / ----------

def test_root_health(api):
    res = api.get("/")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "service": "call-tracker"}


# ---------- login ----------

def test_admin_login_success(api, admin):
    res = login(api, "admin@test.local", PASSWORD)
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"access_token", "token_type", "user"}
    assert body["token_type"] == "bearer"
    assert body["user"] == {"id": admin.id, "name": "Admin", "email": "admin@test.local", "role": "admin"}

    c = claims(body["access_token"])
    assert c["sub"] == admin.id and c["role"] == "admin"
    assert "did" not in c and "dsn" not in c
    # Admin tokens expire after 12 hours.
    left = c["exp"] - datetime.now(timezone.utc).timestamp()
    assert 12 * 3600 - 60 < left <= 12 * 3600

    assert api.get("/admin/agents", headers=bearer(body["access_token"])).status_code == 200


def test_agent_cannot_log_in_with_password(api, make_user):
    # Agents pair by connect code only; the right password gets the generic 401.
    a = make_user(role="agent", name="Asha")
    for password in (PASSWORD, "wrong-password"):
        res = login(api, a.email, password)
        assert res.status_code == 401
        assert res.json() == {"detail": "Incorrect email or password"}


def test_agent_password_attempts_count_toward_throttle(api, make_user, admin):
    a = make_user(role="agent")
    for _ in range(5):
        login(api, a.email, PASSWORD)
    assert login(api, "admin@test.local", PASSWORD).status_code == 429


def test_login_email_is_case_insensitive(api, admin):
    assert login(api, "ADMIN@Test.Local", PASSWORD).status_code == 200


def test_login_works_for_mixed_case_stored_email(api, make_user):
    # Rows written before emails were normalised can hold capitals.
    make_user(role="admin", email="Boss@Test.Local")
    for typed in ("Boss@Test.Local", "boss@test.local", "BOSS@TEST.LOCAL"):
        assert login(api, typed, PASSWORD).status_code == 200


@pytest.mark.parametrize("email,password", [
    ("admin@test.local", "wrong-password"),
    ("nobody@test.local", PASSWORD),
])
def test_login_wrong_credentials(api, admin, email, password):
    res = login(api, email, password)
    assert res.status_code == 401
    assert res.json() == {"detail": "Incorrect email or password"}


def test_login_agent_without_password_cannot_log_in(api, make_user):
    a = make_user(role="agent", with_password=False)
    res = login(api, a.email, "")
    assert res.status_code == 422  # an empty form field counts as missing
    res = login(api, a.email, "anything-at-all")
    assert res.status_code == 401
    assert res.json() == {"detail": "Incorrect email or password"}


def test_login_disabled_user_same_401_as_wrong_password(api, make_user):
    a = make_user(role="admin", is_active=False)
    right = login(api, a.email, PASSWORD)
    wrong = login(api, a.email, "wrong-password")
    for res in (right, wrong):
        assert res.status_code == 401
        assert res.json() == {"detail": "Incorrect email or password"}
        assert "access_token" not in res.json()
    assert right.headers.get("www-authenticate") == wrong.headers.get("www-authenticate")


def test_login_disabled_user_attempts_count_toward_throttle(api, make_user, admin):
    off = make_user(role="admin", is_active=False)
    for _ in range(5):
        login(api, off.email, PASSWORD)
    assert login(api, "admin@test.local", PASSWORD).status_code == 429


def test_login_missing_fields_is_422(api):
    assert api.post("/auth/login", data={"username": "x"}).status_code == 422
    assert api.post("/auth/login", data={}).status_code == 422


# ---------- login rate limiting ----------

def test_sixth_failed_login_is_429_even_with_right_password(api, admin):
    for _ in range(5):
        assert login(api, "admin@test.local", "wrong").status_code == 401
    res = login(api, "admin@test.local", PASSWORD)
    assert res.status_code == 429
    assert res.json() == {"detail": "Too many failed attempts. Please try again in a few minutes."}
    assert res.headers["Retry-After"] == "900"


def test_successful_login_clears_failures(api, admin):
    for _ in range(4):
        login(api, "admin@test.local", "wrong")
    assert login(api, "admin@test.local", PASSWORD).status_code == 200
    for _ in range(4):
        assert login(api, "admin@test.local", "wrong").status_code == 401
    assert login(api, "admin@test.local", PASSWORD).status_code == 200


def test_throttle_is_per_ip_from_last_x_forwarded_for_entry(api, admin):
    # Render appends the real client address, so it is the last entry.
    for _ in range(5):
        login(api, "admin@test.local", "wrong", ip="10.0.0.1, 1.1.1.1")
    assert login(api, "admin@test.local", PASSWORD, ip="1.1.1.1").status_code == 429
    assert login(api, "admin@test.local", PASSWORD, ip="2.2.2.2").status_code == 200
    # No header: the TestClient's own address, not blocked either.
    assert login(api, "admin@test.local", PASSWORD).status_code == 200


def test_spoofed_leading_x_forwarded_for_entries_do_not_bypass_throttle(api, admin):
    # A client can prepend anything it likes; the proxy-added last entry stays the same.
    for i in range(5):
        res = login(api, "admin@test.local", "wrong", ip=f"9.9.9.{i}, 203.0.113.7")
        assert res.status_code == 401
    res = login(api, "admin@test.local", PASSWORD, ip="9.9.9.99, 8.8.8.8, 203.0.113.7")
    assert res.status_code == 429
    assert res.json() == {"detail": "Too many failed attempts. Please try again in a few minutes."}


def test_spoofed_entries_do_not_bypass_connect_throttle(api, make_user):
    a = make_user(role="agent")
    for i in range(20):
        api.post("/devices/connect", json={"connect_code": "DIAL-2222-3333-4444"},
                 headers={"X-Forwarded-For": f"9.9.9.{i}, 203.0.113.7"})
    res = api.post("/devices/connect", json={"connect_code": a.connect_code},
                   headers={"X-Forwarded-For": "1.2.3.4, 203.0.113.7"})
    assert res.status_code == 429


def test_connect_failures_do_not_block_login(api, admin):
    # /devices/connect has its own bucket: 20 bad codes leave login untouched.
    for _ in range(20):
        api.post("/devices/connect", json={"connect_code": "DIAL-XXXX-XXXX-XXXX"})
    assert login(api, "admin@test.local", PASSWORD).status_code == 200


def test_login_failures_do_not_block_connect(api, admin, make_user):
    a = make_user(role="agent")
    for _ in range(5):
        login(api, "admin@test.local", "wrong")
    assert login(api, "admin@test.local", PASSWORD).status_code == 429
    assert api.post("/devices/connect", json={"connect_code": a.connect_code}).status_code == 200


# ---------- the auth gate ----------

def _call(api, method, path, headers):
    return api.request(method, path, headers=headers)


@pytest.mark.parametrize("method,path", ADMIN_ENDPOINTS + AGENT_ENDPOINTS)
def test_no_token_is_401(api, method, path):
    res = _call(api, method, path, {})
    assert res.status_code == 401
    assert res.json() == {"detail": "Not authenticated"}
    assert res.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("method,path", ADMIN_ENDPOINTS + AGENT_ENDPOINTS)
def test_garbage_token_is_401(api, method, path):
    res = _call(api, method, path, bearer("not-a-jwt"))
    assert res.status_code == 401
    assert res.json() == {"detail": "Invalid or expired token"}
    assert res.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("method,path", ADMIN_ENDPOINTS)
def test_agent_token_on_admin_endpoint_is_403(api, agent, method, path):
    res = _call(api, method, path, agent.headers)
    assert res.status_code == 403
    assert res.json() == {"detail": "Admin access required"}


@pytest.mark.parametrize("method,path", ADMIN_ENDPOINTS)
def test_disabled_admin_is_401(api, admin, method, path):
    set_active(admin.id, False)
    res = _call(api, method, path, admin.headers)
    assert res.status_code == 401
    assert res.json() == {"detail": "Invalid or expired token"}


@pytest.mark.parametrize("method,path", AGENT_ENDPOINTS)
def test_disabled_agent_is_401(api, agent, method, path):
    set_active(agent.id, False)
    res = _call(api, method, path, agent.headers)
    assert res.status_code == 401
    assert res.json() == {"detail": "Invalid or expired token"}


def test_reenabling_agent_restores_old_token(api, agent):
    set_active(agent.id, False)
    assert api.get("/recordings/pending", headers=agent.headers).status_code == 401
    set_active(agent.id, True)
    assert api.get("/recordings/pending", headers=agent.headers).status_code == 200


def test_expired_token_is_401(api, admin):
    token = create_token(user_id=admin.id, role="admin", expires_in=timedelta(seconds=-1))
    res = api.get("/admin/stats", headers=bearer(token))
    assert res.status_code == 401
    assert res.json() == {"detail": "Invalid or expired token"}


def test_token_signed_with_other_key_is_401(api, admin):
    token = jwt.encode({"sub": admin.id, "role": "admin"}, "some-other-key", algorithm=ALGORITHM)
    res = api.get("/admin/stats", headers=bearer(token))
    assert res.status_code == 401
    assert res.json() == {"detail": "Invalid or expired token"}


def test_token_without_sub_or_for_unknown_user_is_401(api):
    for payload in ({"role": "admin"}, {"sub": str(uuid.uuid4()), "role": "admin"}):
        token = jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)
        res = api.get("/admin/stats", headers=bearer(token))
        assert res.status_code == 401
        assert res.json() == {"detail": "Invalid or expired token"}


def test_role_comes_from_db_not_token(api, make_user):
    # An agent minting role=admin in the claim still isn't an admin.
    a = make_user(role="agent")
    token = create_token(user_id=a.id, role="admin")
    assert api.get("/admin/stats", headers=bearer(token)).status_code == 403


def test_admin_token_is_accepted_on_agent_endpoints(api, admin):
    # Current behaviour: agent endpoints only require *a* user, any role.
    res = api.get("/recordings/pending", headers=admin.headers)
    assert res.status_code == 200
    assert res.json() == []
    res = api.post("/sync/heartbeat", headers=admin.headers)
    assert res.json() == {"status": "no_device", "synced_at": None}
