"""Agent management (/admin/agents...) and POST /admin/change-password."""
import re
import uuid

import pytest

from app import models
from app.db.session import SessionLocal
from app.core.security import create_token, verify_password
from conftest import PASSWORD, add_call, add_device, bearer, legacy_agent_token

AGENT_KEYS = {
    "id",
    "name",
    "email",
    "role",
    "is_active",
    "call_count",
    "connect_code",
    "employee_code",
}
CODE_RE = re.compile(r"^DIAL-[23456789A-HJKMNP-Z]{4}-[23456789A-HJKMNP-Z]{4}-[23456789A-HJKMNP-Z]{4}$")
SHORT_PW = {"detail": "Password must be at least 8 characters"}
EMAIL_TAKEN = {"detail": "A user with this email already exists"}
NOT_FOUND = {"detail": "Agent not found"}


def login(api, email, password):
    return api.post("/auth/login", data={"username": email, "password": password})


def password_is(user_id, password):
    stored = user_row(user_id).password_hash
    return stored is not None and verify_password(password, stored)


def user_row(user_id):
    db = SessionLocal()
    try:
        return db.get(models.User, user_id)
    finally:
        db.close()


# ---------- POST /admin/agents ----------

def test_create_agent_without_password(api, admin):
    res = api.post("/admin/agents", headers=admin.headers,
                   json={"name": "Asha", "email": "Asha@Example.COM"})
    assert res.status_code == 200
    body = res.json()
    assert set(body) == AGENT_KEYS
    uuid.UUID(body["id"])
    assert body["name"] == "Asha"
    assert body["email"] == "asha@example.com"  # lower-cased
    assert body["role"] == "agent"
    assert body["is_active"] is True
    assert body["call_count"] == 0
    assert body["employee_code"] is None  # not sent = standalone agent
    assert CODE_RE.match(body["connect_code"])
    assert user_row(body["id"]).password_hash is None
    # The new code pairs a phone straight away.
    assert api.post("/devices/connect", json={"connect_code": body["connect_code"]}).status_code == 200


def test_create_agent_with_employee_code_normalizes_it(api, admin):
    res = api.post(
        "/admin/agents",
        headers=admin.headers,
        json={
            "name": "Asha",
            "email": "asha@example.com",
            "employee_code": "  osk-ang-0001  ",
        },
    )

    assert res.status_code == 200
    assert res.json()["employee_code"] == "OSK-ANG-0001"
    assert user_row(res.json()["id"]).workpulse_employee_id == "OSK-ANG-0001"


def test_create_agent_rejects_invalid_employee_code(api, admin):
    for code in ("", "   ", "OSK ANG 0001", "A" * 33):
        res = api.post(
            "/admin/agents",
            headers=admin.headers,
            json={
                "name": "Asha",
                "email": f"{uuid.uuid4()}@example.com",
                "employee_code": code,
            },
        )
        assert res.status_code == 422

def test_create_agent_rejects_duplicate_employee_code_case_insensitively(
    api, admin, new_agent
):
    first = new_agent()

    db = SessionLocal()
    try:
        row = db.get(models.User, first.id)
        row.workpulse_employee_id = "OSK-ANG-0001"
        db.commit()
    finally:
        db.close()

    res = api.post(
        "/admin/agents",
        headers=admin.headers,
        json={
            "name": "Another Agent",
            "email": "another@example.com",
            "employee_code": "osk-ang-0001",
        },
    )

    assert res.status_code == 400


def test_create_agent_with_password_stores_it_but_cannot_log_in(api, admin):
    res = api.post("/admin/agents", headers=admin.headers,
                   json={"name": "Binu", "email": "binu@example.com", "password": "12345678"})
    assert res.status_code == 200
    assert password_is(res.json()["id"], "12345678")
    # Agents never log in with a password: connect code only.
    res = login(api, "binu@example.com", "12345678")
    assert res.status_code == 401
    assert res.json() == {"detail": "Incorrect email or password"}


def test_create_agent_empty_password_means_none(api, admin):
    res = api.post("/admin/agents", headers=admin.headers,
                   json={"name": "C", "email": "c@example.com", "password": ""})
    assert res.status_code == 200
    assert user_row(res.json()["id"]).password_hash is None


def test_create_agent_short_password(api, admin):
    res = api.post("/admin/agents", headers=admin.headers,
                   json={"name": "D", "email": "d@example.com", "password": "1234567"})
    assert res.status_code == 400
    assert res.json() == SHORT_PW
    assert api.get("/admin/agents", headers=admin.headers).json() == []


def test_create_agent_duplicate_email(api, admin, make_user):
    make_user(role="agent", email="taken@example.com")
    for email in ("taken@example.com", "TAKEN@example.com", "admin@test.local"):
        res = api.post("/admin/agents", headers=admin.headers, json={"name": "X", "email": email})
        assert res.status_code == 400, email
        assert res.json() == EMAIL_TAKEN


def test_create_agent_missing_fields_is_422(api, admin):
    assert api.post("/admin/agents", headers=admin.headers, json={"name": "X"}).status_code == 422
    assert api.post("/admin/agents", headers=admin.headers, json={"email": "x@y"}).status_code == 422


def test_create_agent_accepts_any_email_string(api, admin):
    # Current behaviour: email is not validated as an address.
    res = api.post("/admin/agents", headers=admin.headers, json={"name": "Asha", "email": "not-an-email"})
    assert res.status_code == 200
    assert res.json()["email"] == "not-an-email"


BLANKS = ["", " ", "  \t\n "]


@pytest.mark.parametrize("field", ["name", "email"])
@pytest.mark.parametrize("blank", BLANKS)
def test_create_agent_blank_name_or_email_is_422(api, admin, field, blank):
    body = {"name": "Asha", "email": "asha@x.test", field: blank}
    res = api.post("/admin/agents", headers=admin.headers, json=body)
    assert res.status_code == 422
    [err] = res.json()["detail"]
    assert err["loc"] == ["body", field]
    assert err["msg"] == "Value error, must not be blank"
    assert api.get("/admin/agents", headers=admin.headers).json() == []


# ---------- GET /admin/agents ----------

def test_list_agents(api, admin, new_agent):
    binu = new_agent(name="Binu")
    asha = new_agent(name="Asha")
    for _ in range(3):
        add_call(binu)
    add_call(asha)

    res = api.get("/admin/agents", headers=admin.headers)
    assert res.status_code == 200
    body = res.json()
    assert [a["name"] for a in body] == ["Asha", "Binu"]  # by name; admin not listed
    assert body[0] == {
        "id": asha.id,
        "name": "Asha",
        "email": asha.email,
        "role": "agent",
        "is_active": True,
        "call_count": 1,
        "connect_code": asha.connect_code,
        "employee_code": None,
    }
    assert body[1]["call_count"] == 3


def test_list_agents_includes_disabled_and_zero_calls(api, admin, make_user):
    make_user(role="agent", name="Off", is_active=False)
    [a] = api.get("/admin/agents", headers=admin.headers).json()
    assert (a["name"], a["is_active"], a["call_count"]) == ("Off", False, 0)


def test_list_agents_empty(api, admin):
    assert api.get("/admin/agents", headers=admin.headers).json() == []


def test_list_counts_calls_on_agents_device_like_delete(api, admin, new_agent, make_user):
    a = new_agent(name="Asha")
    other = make_user(role="agent", name="Binu")
    add_call(a, user_id=other.id)  # on a's device, attributed to Binu
    body = {x["name"]: x["call_count"] for x in api.get("/admin/agents", headers=admin.headers).json()}
    assert body == {"Asha": 1, "Binu": 1}
    res = api.delete(f"/admin/agents/{a.id}", headers=admin.headers)
    assert res.json() == {"detail": "Cannot delete: this agent has 1 calls. Disable them instead."}


def test_create_and_update_email_race_is_400(api, admin, make_user, monkeypatch):
    # Another request takes the email between the early check and the commit.
    from app.services import agent_service
    monkeypatch.setattr(agent_service, "email_taken", lambda *a, **kw: False)
    make_user(role="agent", email="taken@x.test")
    res = api.post("/admin/agents", headers=admin.headers,
                   json={"name": "Asha", "email": "taken@x.test"})
    assert (res.status_code, res.json()) == (400, EMAIL_TAKEN)
    other = make_user(role="agent")
    res = api.put(f"/admin/agents/{other.id}", headers=admin.headers,
                  json={"name": "X", "email": "taken@x.test"})
    assert (res.status_code, res.json()) == (400, EMAIL_TAKEN)


def test_create_duplicate_check_ignores_stored_case(api, admin, make_user):
    make_user(role="agent", email="Legacy@X.test")  # written before normalisation
    res = api.post("/admin/agents", headers=admin.headers,
                   json={"name": "Asha", "email": "legacy@x.test"})
    assert (res.status_code, res.json()) == (400, EMAIL_TAKEN)


# ---------- PUT /admin/agents/{id} ----------

def test_update_agent(api, admin, new_agent):
    a = new_agent(name="Asha")
    add_call(a)
    add_call(a)
    res = api.put(f"/admin/agents/{a.id}", headers=admin.headers, json={
        "name": "Asha K", "email": "ASHA.K@Example.com", "password": "new-pass-1", "is_active": True,
    })
    assert res.status_code == 200
    assert res.json() == {
        "id": a.id,
        "name": "Asha K",
        "email": "asha.k@example.com",
        "role": "agent",
        "is_active": True,
        "call_count": 2,
        "connect_code": a.connect_code,
        "employee_code": None,
    }
    assert password_is(a.id, "new-pass-1")
    assert not password_is(a.id, PASSWORD)

def test_update_agent_preserves_employee_code_when_omitted(api, admin, new_agent):
    a = new_agent()

    db = SessionLocal()
    try:
        row = db.get(models.User, a.id)
        row.workpulse_employee_id = "OSK-ANG-0001"
        db.commit()
    finally:
        db.close()

    res = api.put(
        f"/admin/agents/{a.id}",
        headers=admin.headers,
        json={"name": a.name, "email": a.email},
    )

    assert res.status_code == 200
    assert res.json()["employee_code"] == "OSK-ANG-0001"
    assert user_row(a.id).workpulse_employee_id == "OSK-ANG-0001"


def test_update_agent_cannot_clear_employee_code(api, admin, new_agent):
    a = new_agent()

    db = SessionLocal()
    try:
        row = db.get(models.User, a.id)
        row.workpulse_employee_id = "OSK-ANG-0001"
        db.commit()
    finally:
        db.close()

    res = api.put(
        f"/admin/agents/{a.id}",
        headers=admin.headers,
        json={"name": a.name, "email": a.email, "employee_code": None},
    )

    assert res.status_code == 400
    assert user_row(a.id).workpulse_employee_id == "OSK-ANG-0001"


def test_update_agent_cannot_change_employee_code(api, admin, new_agent):
    a = new_agent()

    db = SessionLocal()
    try:
        row = db.get(models.User, a.id)
        row.workpulse_employee_id = "OSK-ANG-0001"
        db.commit()
    finally:
        db.close()

    res = api.put(
        f"/admin/agents/{a.id}",
        headers=admin.headers,
        json={
            "name": a.name,
            "email": a.email,
            "employee_code": "OSK-ANG-0002",
        },
    )

    assert res.status_code == 400
    assert user_row(a.id).workpulse_employee_id == "OSK-ANG-0001"


def test_update_agent_can_assign_employee_code_once(api, admin, new_agent):
    a = new_agent()

    res = api.put(
        f"/admin/agents/{a.id}",
        headers=admin.headers,
        json={
            "name": a.name,
            "email": a.email,
            "employee_code": "  osk-ang-0001  ",
        },
    )

    assert res.status_code == 200
    assert res.json()["employee_code"] == "OSK-ANG-0001"
    assert user_row(a.id).workpulse_employee_id == "OSK-ANG-0001"


EMPLOYEE_CODE_TAKEN = {"detail": "This employee code is already assigned to another agent"}
EMPLOYEE_CODE_IMMUTABLE = {"detail": "An assigned employee code cannot be changed or cleared"}


def put_agent(api, admin, a, **extra):
    """PUT /admin/agents/{id} with the agent's current name/email plus extra fields."""
    return api.put(f"/admin/agents/{a.id}", headers=admin.headers,
                   json={"name": a.name, "email": a.email, **extra})


def test_update_assigning_another_agents_code_is_400_in_any_case(api, admin, new_agent):
    taken, a = new_agent(), new_agent()
    assert put_agent(api, admin, taken, employee_code="OSK-ANG-0001").status_code == 200
    for code in ("OSK-ANG-0001", "osk-ang-0001", "  Osk-Ang-0001 "):
        res = put_agent(api, admin, a, employee_code=code)
        assert (res.status_code, res.json()) == (400, EMPLOYEE_CODE_TAKEN)
    assert user_row(a.id).workpulse_employee_id is None


def test_update_resending_own_code_in_any_case_keeps_it(api, admin, new_agent):
    a = new_agent()
    assert put_agent(api, admin, a, employee_code="OSK-ANG-0001").status_code == 200
    for code in ("OSK-ANG-0001", " osk-ang-0001 "):
        res = put_agent(api, admin, a, employee_code=code)
        assert res.status_code == 200
        assert res.json()["employee_code"] == "OSK-ANG-0001"


def test_update_changing_or_clearing_a_code_explains_why(api, admin, new_agent):
    a = new_agent()
    assert put_agent(api, admin, a, employee_code="OSK-ANG-0001").status_code == 200
    for code in ("OSK-ANG-0002", None):
        res = put_agent(api, admin, a, employee_code=code)
        assert (res.status_code, res.json()) == (400, EMPLOYEE_CODE_IMMUTABLE)
    assert user_row(a.id).workpulse_employee_id == "OSK-ANG-0001"


@pytest.mark.parametrize("code", ["", "   ", "OSK ANG 0001", "OSK/ANG", "ÖSK-1", "A" * 33, 1234])
def test_update_rejects_invalid_employee_code(api, admin, new_agent, code):
    a = new_agent()
    res = put_agent(api, admin, a, employee_code=code)
    assert res.status_code == 422
    assert user_row(a.id).workpulse_employee_id is None


def test_employee_code_32_characters_is_the_limit(api, admin, new_agent):
    res = api.post("/admin/agents", headers=admin.headers,
                   json={"name": "Long", "email": "long@example.com", "employee_code": "a" * 32})
    assert (res.status_code, res.json()["employee_code"]) == (200, "A" * 32)
    res = put_agent(api, admin, new_agent(), employee_code="b" * 32)
    assert (res.status_code, res.json()["employee_code"]) == (200, "B" * 32)
    assert put_agent(api, admin, new_agent(), employee_code="c" * 33).status_code == 422


def test_invalid_employee_code_messages(api, admin):
    cases = {
        "   ": "Value error, Employee code must not be blank",
        "A" * 33: "Value error, Employee code must not exceed 32 characters",
        "OSK ANG": "Value error, Employee code may only contain letters, numbers, dots, "
                   "underscores and hyphens",
    }
    for code, msg in cases.items():
        res = api.post("/admin/agents", headers=admin.headers,
                       json={"name": "X", "email": f"{uuid.uuid4()}@example.com", "employee_code": code})
        assert res.status_code == 422
        assert [e["msg"] for e in res.json()["detail"]] == [msg]


def test_standalone_agent_stays_unmapped(api, admin, new_agent):
    a = new_agent()
    for extra in ({}, {"employee_code": None}, {"is_active": False}, {"is_active": True}):
        res = put_agent(api, admin, a, **extra)
        assert (res.status_code, res.json()["employee_code"]) == (200, None)
    res = api.post(f"/admin/agents/{a.id}/regenerate-code", headers=admin.headers)
    assert (res.status_code, res.json()["employee_code"]) == (200, None)
    assert user_row(a.id).workpulse_employee_id is None


def test_update_blank_or_missing_password_keeps_it(api, admin, make_user):
    a = make_user(role="agent")
    for extra in ({}, {"password": ""}, {"password": None}):
        res = api.put(f"/admin/agents/{a.id}", headers=admin.headers,
                      json={"name": "N", "email": a.email, **extra})
        assert res.status_code == 200
        assert password_is(a.id, PASSWORD)


def test_update_missing_is_active_keeps_status(api, admin, make_user):
    a = make_user(role="agent", is_active=False)
    res = api.put(f"/admin/agents/{a.id}", headers=admin.headers, json={"name": "N", "email": a.email})
    assert res.json()["is_active"] is False


def test_update_disable_revokes_and_enable_restores(api, admin, new_agent):
    a = new_agent()
    pw_token = legacy_agent_token(a.id)  # issued by the old agent password login

    res = api.put(f"/admin/agents/{a.id}", headers=admin.headers,
                  json={"name": a.name, "email": a.email, "is_active": False})
    assert res.json()["is_active"] is False
    for h in (a.headers, bearer(pw_token)):
        r = api.get("/recordings/pending", headers=h)
        assert r.status_code == 401
        assert r.json() == {"detail": "Invalid or expired token"}
    assert api.post("/devices/connect", json={"connect_code": a.connect_code}).status_code == 401

    api.put(f"/admin/agents/{a.id}", headers=admin.headers,
            json={"name": a.name, "email": a.email, "is_active": True})
    assert api.get("/recordings/pending", headers=a.headers).status_code == 200


def test_update_short_password(api, admin, make_user):
    a = make_user(role="agent")
    res = api.put(f"/admin/agents/{a.id}", headers=admin.headers,
                  json={"name": "N", "email": a.email, "password": "short"})
    assert res.status_code == 400
    assert res.json() == SHORT_PW
    assert user_row(a.id).name == a.name  # nothing saved


def test_update_password_exactly_min_length(api, admin, make_user):
    a = make_user(role="agent")
    res = api.put(f"/admin/agents/{a.id}", headers=admin.headers,
                  json={"name": "N", "email": a.email, "password": "8chars!!"})
    assert res.status_code == 200


def test_update_email_clash(api, admin, make_user):
    a = make_user(role="agent")
    b = make_user(role="agent")
    for email in (b.email, b.email.upper(), "admin@test.local"):
        res = api.put(f"/admin/agents/{a.id}", headers=admin.headers, json={"name": "N", "email": email})
        assert res.status_code == 400
        assert res.json() == EMAIL_TAKEN
    # Keeping your own email is fine.
    res = api.put(f"/admin/agents/{a.id}", headers=admin.headers, json={"name": "N", "email": a.email})
    assert res.status_code == 200


def test_update_not_found(api, admin):
    for target in (str(uuid.uuid4()), admin.id):  # admins can't be edited here
        res = api.put(f"/admin/agents/{target}", headers=admin.headers, json={"name": "N", "email": "n@x"})
        assert res.status_code == 404
        assert res.json() == NOT_FOUND


def test_update_bad_uuid_is_422(api, admin):
    res = api.put("/admin/agents/not-a-uuid", headers=admin.headers, json={"name": "N", "email": "n@x"})
    assert res.status_code == 422


def test_update_requires_name_and_email(api, admin, make_user):
    a = make_user(role="agent")
    assert api.put(f"/admin/agents/{a.id}", headers=admin.headers,
                   json={"is_active": False}).status_code == 422


@pytest.mark.parametrize("field", ["name", "email"])
@pytest.mark.parametrize("blank", BLANKS)
def test_update_blank_name_or_email_is_422(api, admin, make_user, field, blank):
    a = make_user(role="agent", name="Old")
    body = {"name": "New", "email": a.email, field: blank}
    res = api.put(f"/admin/agents/{a.id}", headers=admin.headers, json=body)
    assert res.status_code == 422
    assert res.json()["detail"][0]["loc"] == ["body", field]
    assert user_row(a.id).name == "Old"


def test_names_with_surrounding_spaces_are_kept_as_sent(api, admin):
    res = api.post("/admin/agents", headers=admin.headers, json={"name": " Asha ", "email": "a@x.test"})
    assert (res.status_code, res.json()["name"]) == (200, " Asha ")


# ---------- POST /admin/agents/{id}/regenerate-code ----------

def test_regenerate_code(api, admin, new_agent):
    a = new_agent(name="Asha")
    add_call(a)
    res = api.post(f"/admin/agents/{a.id}/regenerate-code", headers=admin.headers)
    assert res.status_code == 200
    body = res.json()
    assert set(body) == AGENT_KEYS
    assert body["connect_code"] != a.connect_code and CODE_RE.match(body["connect_code"])
    assert {k: body[k] for k in ("id", "name", "email", "role", "is_active", "call_count",
                                 "employee_code")} == {
        "id": a.id, "name": "Asha", "email": a.email, "role": "agent", "is_active": True, "call_count": 1,
        "employee_code": None,
    }
    assert user_row(a.id).connect_code == body["connect_code"]


def test_regenerate_code_not_found(api, admin):
    for target in (str(uuid.uuid4()), admin.id):
        res = api.post(f"/admin/agents/{target}/regenerate-code", headers=admin.headers)
        assert res.status_code == 404
        assert res.json() == NOT_FOUND
    assert api.post("/admin/agents/nope/regenerate-code", headers=admin.headers).status_code == 422


# ---------- DELETE /admin/agents/{id} ----------

def test_delete_agent_without_calls(api, admin, new_agent):
    a = new_agent()
    res = api.delete(f"/admin/agents/{a.id}", headers=admin.headers)
    assert res.status_code == 200
    assert res.json() == {"deleted": a.id}
    assert user_row(a.id) is None
    db = SessionLocal()
    assert db.query(models.Device).filter(models.Device.user_id == a.id).count() == 0
    db.close()
    # Gone: a second delete is 404, and the token no longer works.
    assert api.delete(f"/admin/agents/{a.id}", headers=admin.headers).json() == NOT_FOUND
    assert api.get("/recordings/pending", headers=a.headers).status_code == 401


def test_delete_blocked_when_agent_has_calls(api, admin, new_agent):
    a = new_agent()
    add_call(a)
    add_call(a)
    res = api.delete(f"/admin/agents/{a.id}", headers=admin.headers)
    assert res.status_code == 400
    assert res.json() == {"detail": "Cannot delete: this agent has 2 calls. Disable them instead."}
    assert user_row(a.id) is not None


def test_delete_blocked_by_call_on_agents_device_from_other_user(api, admin, new_agent, make_user):
    a = new_agent()
    other = make_user(role="agent")
    add_call(a, user_id=other.id)  # on a's device, attributed to someone else
    res = api.delete(f"/admin/agents/{a.id}", headers=admin.headers)
    assert res.status_code == 400
    assert res.json() == {"detail": "Cannot delete: this agent has 1 calls. Disable them instead."}


def repair(api, agent):
    """Pair the agent's account on a new phone: a new active device row."""
    res = api.post("/devices/connect", json={"connect_code": agent.connect_code})
    assert res.status_code == 200
    agent.old_device_id, agent.device_id = agent.device_id, res.json()["device_id"]
    agent.headers = bearer(res.json()["access_token"])


def test_call_count_includes_calls_on_replaced_devices(api, admin, new_agent):
    a = new_agent(name="Asha")
    add_call(a)
    repair(api, a)
    add_call(a)
    add_call(a)
    [row] = [x for x in api.get("/admin/agents", headers=admin.headers).json() if x["id"] == a.id]
    assert row["call_count"] == 3


def test_delete_blocked_by_call_on_a_replaced_device(api, admin, new_agent, make_user):
    a = new_agent()
    other = make_user(role="agent")
    add_call(a, user_id=other.id)  # on a's first phone, attributed to someone else
    repair(api, a)                 # nothing on the active device
    res = api.delete(f"/admin/agents/{a.id}", headers=admin.headers)
    assert res.status_code == 400
    assert res.json() == {"detail": "Cannot delete: this agent has 1 calls. Disable them instead."}


def test_delete_agent_without_calls_removes_every_device_row(api, admin, new_agent):
    a = new_agent()
    repair(api, a)
    repair(api, a)
    db = SessionLocal()
    try:
        assert db.query(models.Device).filter(models.Device.user_id == a.id).count() == 3
        res = api.delete(f"/admin/agents/{a.id}", headers=admin.headers)
        assert res.status_code == 200
        assert db.query(models.Device).filter(models.Device.user_id == a.id).count() == 0
    finally:
        db.close()


def test_delete_not_found(api, admin):
    for target in (str(uuid.uuid4()), admin.id):
        res = api.delete(f"/admin/agents/{target}", headers=admin.headers)
        assert res.status_code == 404
        assert res.json() == NOT_FOUND
    assert api.delete("/admin/agents/nope", headers=admin.headers).status_code == 422


def test_delete_agent_with_device_row(api, admin, make_user):
    a = make_user(role="agent")
    add_device(a.id)
    assert api.delete(f"/admin/agents/{a.id}", headers=admin.headers).status_code == 200


# ---------- POST /admin/change-password ----------

def change(api, admin, current, new):
    return api.post("/admin/change-password", headers=admin.headers,
                    json={"current_password": current, "new_password": new})


def test_change_password_success(api, admin):
    res = change(api, admin, PASSWORD, "brand-new-pass")
    assert res.status_code == 200
    assert res.json() == {"ok": True}
    assert login(api, "admin@test.local", "brand-new-pass").status_code == 200
    assert login(api, "admin@test.local", PASSWORD).status_code == 401
    # The token in use stays valid.
    assert api.get("/admin/stats", headers=admin.headers).status_code == 200


def test_change_password_exactly_min_length(api, admin):
    assert change(api, admin, PASSWORD, "12345678").json() == {"ok": True}


@pytest.mark.parametrize("current,new,detail", [
    ("wrong-current", "brand-new-pass", "Current password is incorrect"),
    ("wrong-current", "short", "Current password is incorrect"),  # checked first
    (PASSWORD, "1234567", "New password must be at least 8 characters"),
    (PASSWORD, PASSWORD, "New password must be different from the current password"),
    (PASSWORD, "x" * 73, "Password must be at most 72 bytes"),
    (PASSWORD, "é" * 37, "Password must be at most 72 bytes"),  # 37 characters, 74 bytes
])
def test_change_password_errors(api, admin, current, new, detail):
    res = change(api, admin, current, new)
    assert res.status_code == 400
    assert res.json() == {"detail": detail}
    assert login(api, "admin@test.local", PASSWORD).status_code == 200  # unchanged


def test_change_password_exactly_72_bytes(api, admin):
    new = "é" * 36  # 72 bytes
    assert change(api, admin, PASSWORD, new).json() == {"ok": True}
    assert login(api, "admin@test.local", new).status_code == 200


# ---------- change-password throttle (per admin) ----------

TOO_MANY = {"detail": "Too many failed attempts. Please try again in a few minutes."}


def test_sixth_wrong_current_password_is_429_even_when_right(api, admin):
    for _ in range(5):
        assert change(api, admin, "wrong-current", "brand-new-pass").status_code == 400
    res = change(api, admin, PASSWORD, "brand-new-pass")
    assert res.status_code == 429
    assert res.json() == TOO_MANY
    assert 0 < int(res.headers["retry-after"]) <= 15 * 60
    assert login(api, "admin@test.local", PASSWORD).status_code == 200  # unchanged


def test_change_password_success_clears_failures(api, admin):
    for _ in range(4):
        change(api, admin, "wrong-current", "brand-new-pass")
    assert change(api, admin, PASSWORD, "brand-new-pass").status_code == 200
    for _ in range(4):
        assert change(api, admin, "wrong-current", "another-pass").status_code == 400
    assert change(api, admin, "brand-new-pass", "another-pass").status_code == 200


def test_only_wrong_current_passwords_count(api, admin):
    for new in ["short"] * 3 + ["x" * 73] * 3 + [PASSWORD] * 3:
        assert change(api, admin, PASSWORD, new).status_code == 400
    assert change(api, admin, PASSWORD, "brand-new-pass").status_code == 200


def test_change_password_throttle_is_per_admin(api, admin, make_user):
    other = make_user(role="admin")
    other.headers = bearer(create_token(user_id=other.id, role="admin"))
    for _ in range(5):
        change(api, admin, "wrong-current", "brand-new-pass")
    assert change(api, admin, PASSWORD, "brand-new-pass").status_code == 429
    assert change(api, other, PASSWORD, "brand-new-pass").status_code == 200


def test_change_password_throttle_is_separate_from_login(api, admin):
    for _ in range(5):
        change(api, admin, "wrong-current", "brand-new-pass")
    assert login(api, "admin@test.local", PASSWORD).status_code == 200
    for _ in range(5):
        login(api, "admin@test.local", "wrong-password")
    assert change(api, admin, PASSWORD, "brand-new-pass").status_code == 429  # still its own block
    assert login(api, "admin@test.local", PASSWORD).status_code == 429


def test_change_password_missing_fields_is_422(api, admin):
    res = api.post("/admin/change-password", headers=admin.headers, json={"current_password": PASSWORD})
    assert res.status_code == 422
