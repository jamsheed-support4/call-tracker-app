"""/integrations/*: the read-only CRM and WorkPulse API (X-API-Key, one key per
client, scopes per route), its filters, paging, response shape and recording links."""
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from jose import jwt

from app import models
from app.api.routes import integrations as integration_routes
from app.core import config
from app.core.employee_code import BAD_CHARACTERS, BLANK, TOO_LONG
from app.core.security import create_token
from app.db.session import SessionLocal
from app.services import integration_service
from conftest import add_call, add_recording, ist, set_active

KEY = "test-integration-key-0123456789abcdef"  # the CRM's
H = {"X-API-Key": KEY}
WP_KEY = "test-workpulse-key-fedcba9876543210"
WP = {"X-API-Key": WP_KEY}
CALL_A = "11111111-1111-1111-1111-111111111111"
SCOPE_NOT_GRANTED = {"detail": "This API key may not use this endpoint"}


def _set_keys(monkeypatch, crm=None, workpulse=None, workpulse_recordings=False):
    """Exactly these settings (None = unset), whatever .env or the environment hold."""
    monkeypatch.setattr(config, "integration_settings", config.IntegrationSettings(
        integration_api_key=crm, workpulse_integration_api_key=workpulse,
        workpulse_recording_access=workpulse_recordings, _env_file=None))


def _set_key(monkeypatch, value):
    """The CRM's key only (WorkPulse's unset)."""
    _set_keys(monkeypatch, crm=value)


@pytest.fixture
def key(monkeypatch):
    _set_key(monkeypatch, KEY)


@pytest.fixture
def both_keys(monkeypatch):
    _set_keys(monkeypatch, crm=KEY, workpulse=WP_KEY)


def _map_to_workpulse(agent, code="OSK-ANG-0001"):
    """Give `agent` a WorkPulse employee code. WorkPulse's key sees only agents
    with a code and their calls; the CRM's sees every agent (codes are optional)."""
    _update_user(agent.id, workpulse_employee_id=code)


def calls(api, **params):
    res = api.get("/integrations/calls", headers=H, params=params)
    assert res.status_code == 200, res.text
    return res.json()


def agents(api, headers=H, **params):
    res = api.get("/integrations/agents", headers=headers, params=params)
    assert res.status_code == 200, res.text
    return res.json()


def ids(body):
    return [c["id"] for c in body["items"]]


# ---------- auth ----------

ENDPOINTS = [
    "/integrations/agents",
    "/integrations/calls",
    f"/integrations/calls/{CALL_A}",
    f"/integrations/calls/{CALL_A}/recording-url",
]


@pytest.mark.parametrize("path", ENDPOINTS)
def test_missing_key_is_401(api, key, path):
    assert api.get(path).status_code == 401


@pytest.mark.parametrize("path", ENDPOINTS)
def test_wrong_key_is_401(api, key, path):
    assert api.get(path, headers={"X-API-Key": KEY + "x"}).status_code == 401
    assert api.get(path, headers={"X-API-Key": "ключ".encode()}).status_code == 401  # non-ASCII: no 500


@pytest.mark.parametrize("unset", [None, "", "   "])
@pytest.mark.parametrize("path", ENDPOINTS + [f"/integrations/recordings/{CALL_A}?token=x"])
def test_key_unset_in_settings_is_503(api, monkeypatch, path, unset):
    _set_key(monkeypatch, unset)
    assert api.get(path, headers=H).status_code == 503
    assert api.get(path).status_code == 503


@pytest.mark.parametrize("path", ENDPOINTS)
def test_admin_token_is_401(api, key, admin_headers, path):
    assert api.get(path, headers=admin_headers).status_code == 401


@pytest.mark.parametrize("path", ENDPOINTS)
def test_agent_token_is_401(api, key, agent_headers, path):
    assert api.get(path, headers=agent_headers).status_code == 401


@pytest.mark.parametrize("path", ["/admin/calls", "/admin/agents", "/admin/stats", "/recordings/pending"])
def test_api_key_does_not_work_on_other_routes(api, key, path):
    assert api.get(path, headers=H).status_code == 401


# ---------- auth: one key per client (CRM, WorkPulse) ----------

def test_both_clients_get_the_same_data(api, both_keys, agent):
    _map_to_workpulse(agent)  # unmapped agents are the CRM's only (tests below)
    add_call(agent)
    for path in ("/integrations/agents", "/integrations/calls"):
        crm, workpulse = api.get(path, headers=H), api.get(path, headers=WP)
        assert crm.status_code == workpulse.status_code == 200, path
        assert crm.json() == workpulse.json(), path


def test_crm_key_alone_works_as_before(api, key, agent):
    add_call(agent)
    assert calls(api)["total"] == 1
    assert [a["id"] for a in agents(api)] == [agent.id]
    assert api.get("/integrations/agents", headers=WP).status_code == 401  # WorkPulse's key isn't set


def test_workpulse_key_alone_works(api, monkeypatch, agent):
    _set_keys(monkeypatch, workpulse=WP_KEY)
    _map_to_workpulse(agent)
    add_call(agent)
    assert [a["id"] for a in agents(api, headers=WP)] == [agent.id]
    assert api.get("/integrations/calls", headers=WP).json()["total"] == 1
    assert api.get("/integrations/agents", headers=H).status_code == 401  # the CRM's key isn't set
    # A key is configured, so the API is on: no key is a 401, not a 503.
    assert api.get("/integrations/agents").status_code == 401


def test_rotating_one_key_leaves_the_other_working(api, monkeypatch):
    _set_keys(monkeypatch, crm=KEY, workpulse=WP_KEY + "-rotated")
    assert api.get("/integrations/agents", headers=WP).status_code == 401
    assert api.get("/integrations/agents", headers=H).status_code == 200
    _set_keys(monkeypatch, crm=KEY + "-rotated", workpulse=WP_KEY)
    assert api.get("/integrations/agents", headers=H).status_code == 401
    assert api.get("/integrations/agents", headers=WP).status_code == 200


@pytest.mark.parametrize("path", ENDPOINTS)
def test_wrong_keys_are_401_with_both_keys_set(api, both_keys, path):
    assert api.get(path).status_code == 401
    for wrong in (WP_KEY + "x", WP_KEY[:-1], WP_KEY.upper(), KEY + WP_KEY, "ключ".encode()):
        assert api.get(path, headers={"X-API-Key": wrong}).status_code == 401, wrong


@pytest.mark.parametrize("path", ENDPOINTS)
def test_login_tokens_are_401_with_both_keys_set(api, both_keys, admin_headers, agent_headers, path):
    assert api.get(path, headers=admin_headers).status_code == 401
    assert api.get(path, headers=agent_headers).status_code == 401


@pytest.mark.parametrize("path", ["/admin/calls", "/admin/agents", "/admin/stats", "/recordings/pending"])
def test_workpulse_key_does_not_work_on_other_routes(api, both_keys, path):
    assert api.get(path, headers=WP).status_code == 401


@pytest.mark.parametrize("unset", [None, "", "   "])
def test_no_key_set_is_503_for_every_client(api, monkeypatch, unset):
    _set_keys(monkeypatch, crm=unset, workpulse=unset)
    for headers in (H, WP, {}):
        assert api.get("/integrations/agents", headers=headers).status_code == 503


# ---------- authorization: what each client may read ----------

def test_scopes_per_client():
    off = config.IntegrationSettings(workpulse_recording_access=False, _env_file=None)
    on = config.IntegrationSettings(workpulse_recording_access=True, _env_file=None)
    everything = {config.SCOPE_AGENTS, config.SCOPE_CALLS, config.SCOPE_RECORDINGS}
    assert off.scopes(config.INTEGRATION_CRM) == on.scopes(config.INTEGRATION_CRM) == everything
    assert off.scopes(config.INTEGRATION_WORKPULSE) == {config.SCOPE_AGENTS, config.SCOPE_CALLS}
    assert on.scopes(config.INTEGRATION_WORKPULSE) == everything
    assert off.scopes("erp") == on.scopes("erp") == frozenset()


def test_workpulse_recording_access_is_off_unless_set(monkeypatch):
    monkeypatch.delenv("WORKPULSE_RECORDING_ACCESS", raising=False)
    assert config.IntegrationSettings(_env_file=None).workpulse_recording_access is False
    monkeypatch.setenv("WORKPULSE_RECORDING_ACCESS", "true")
    assert config.IntegrationSettings(_env_file=None).workpulse_recording_access is True


def test_workpulse_reads_agents_and_calls_with_contact_details(api, both_keys, agent):
    _map_to_workpulse(agent)
    cid = add_call(agent, number="09876543210", contact_name="Ravi")
    assert [a["id"] for a in agents(api, headers=WP)] == [agent.id]
    listed = api.get("/integrations/calls", headers=WP, params={"agent_ids": agent.id})
    assert [c["id"] for c in listed.json()["items"]] == [cid]
    one = api.get(f"/integrations/calls/{cid}", headers=WP)
    assert one.status_code == 200
    assert (one.json()["phone"], one.json()["contact_name"]) == ("+919876543210", "Ravi")


def test_workpulse_gets_no_recording_links_unless_granted(api, both_keys, agent, fake_storage):
    cid = _recorded_call(agent, fake_storage)
    for path in (f"/integrations/calls/{cid}/recording-url",
                 f"/integrations/calls/{CALL_A}/recording-url",  # no such call: still 403, nothing revealed
                 "/integrations/calls/abc/recording-url"):       # malformed id: still 403
        res = api.get(path, headers=WP)
        assert (res.status_code, res.json()) == (403, SCOPE_NOT_GRANTED), path
    assert api.get(f"/integrations/calls/{cid}/recording-url", headers=H).status_code == 200  # the CRM may


@pytest.mark.parametrize("workpulse_recordings", [False, True])
def test_crm_reads_everything_whatever_workpulse_may(api, monkeypatch, agent, fake_storage,
                                                     workpulse_recordings):
    _set_keys(monkeypatch, crm=KEY, workpulse=WP_KEY, workpulse_recordings=workpulse_recordings)
    cid = _recorded_call(agent, fake_storage)
    for path in ("/integrations/agents", "/integrations/calls", f"/integrations/calls/{cid}",
                 f"/integrations/calls/{cid}/recording-url"):
        assert api.get(path, headers=H).status_code == 200, path


# ---------- WorkPulse sees only agents with an employee code ----------

@pytest.fixture
def mapped_and_unmapped(new_agent):
    """Asha (employee code, 3 calls) and Binu (no code, 2 calls)."""
    asha, binu = new_agent(name="Asha"), new_agent(name="Binu")
    _map_to_workpulse(asha)
    return SimpleNamespace(
        asha=asha, binu=binu,
        asha_calls=[add_call(asha) for _ in range(3)],
        binu_calls=[add_call(binu) for _ in range(2)],
    )


def test_workpulse_lists_only_mapped_agents(api, both_keys, mapped_and_unmapped):
    m = mapped_and_unmapped
    assert [a["id"] for a in agents(api, headers=WP)] == [m.asha.id]
    assert agents(api, headers=WP, employee_code="OSK-ANG-0001")[0]["id"] == m.asha.id
    # The CRM still sees every agent: a code is optional.
    assert {a["id"] for a in agents(api)} == {m.asha.id, m.binu.id}


def test_workpulse_pages_and_total_use_the_same_filter(api, both_keys, mapped_and_unmapped):
    """Paging through WorkPulse's view gives exactly the mapped agent's calls,
    and total counts only those, on every page."""
    m = mapped_and_unmapped
    pages = [api.get("/integrations/calls", headers=WP, params={"page": p, "page_size": 2}).json()
             for p in (1, 2, 3)]
    assert [p["total"] for p in pages] == [3, 3, 3]
    assert [len(p["items"]) for p in pages] == [2, 1, 0]
    assert sorted(cid for p in pages for cid in ids(p)) == sorted(m.asha_calls)
    assert calls(api)["total"] == 5  # the CRM: every call


def test_workpulse_cannot_ask_for_an_unmapped_agents_calls(api, both_keys, mapped_and_unmapped):
    m = mapped_and_unmapped

    def wp(**params):
        res = api.get("/integrations/calls", headers=WP, params=params)
        assert res.status_code == 200, res.text
        return res.json()

    only_binu = wp(agent_ids=m.binu.id)
    assert (only_binu["items"], only_binu["total"]) == ([], 0)
    both = wp(agent_ids=f"{m.binu.id},{m.asha.id}")
    assert (sorted(ids(both)), both["total"]) == (sorted(m.asha_calls), 3)
    assert calls(api, agent_ids=m.binu.id)["total"] == 2  # the CRM's filter is unchanged


def test_workpulse_gets_404_for_an_unmapped_agents_call(api, monkeypatch, mapped_and_unmapped,
                                                        fake_storage):
    """The same 404 as an unknown call, so nothing about it is revealed."""
    _set_keys(monkeypatch, crm=KEY, workpulse=WP_KEY, workpulse_recordings=True)
    m = mapped_and_unmapped
    hidden = _recorded_call(m.binu, fake_storage)
    shown = _recorded_call(m.asha, fake_storage)
    for path in ("/integrations/calls/{}", "/integrations/calls/{}/recording-url"):
        res = api.get(path.format(hidden), headers=WP)
        assert (res.status_code, res.json()) == (404, {"detail": "Call not found"}), path
        assert api.get(path.format(hidden), headers=H).status_code == 200, path  # the CRM may
        assert api.get(path.format(shown), headers=WP).status_code == 200, path


def test_workpulse_sees_nothing_when_no_agent_is_mapped(api, both_keys, agent):
    """No agent with a code means no calls, never every call."""
    add_call(agent)
    assert agents(api, headers=WP) == []
    body = api.get("/integrations/calls", headers=WP).json()
    assert (body["items"], body["total"]) == ([], 0)
    assert calls(api)["total"] == 1


def test_every_integration_route_requires_a_scope(api, monkeypatch):
    """A client holding no scope gets 403 on every key-protected route, so no
    route (one added later included) can skip the scope check."""
    _set_keys(monkeypatch, workpulse=WP_KEY)
    monkeypatch.setattr(config.IntegrationSettings, "scopes", lambda self, client: frozenset())
    routes = integration_routes.router.routes
    assert routes
    for route in routes:
        for method in route.methods:
            res = api.request(method, route.path.replace("{call_id}", CALL_A), headers=WP)
            assert res.status_code == 403, (method, route.path)


def test_openapi_documents_x_api_key_on_every_key_protected_route(api):
    """/openapi.json tells clients to send X-API-Key on every key-protected
    route. It once said X-Internal-Job-Token: both headers had FastAPI's
    default scheme name, so one replaced the other in the spec."""
    spec = api.get("/openapi.json").json()
    schemes = spec["components"]["securitySchemes"]
    routes = integration_routes.router.routes
    assert routes
    for route in routes:
        for method in route.methods:
            security = spec["paths"][route.path][method.lower()]["security"]
            documented = [schemes[name] for requirement in security for name in requirement]
            assert documented == [{"type": "apiKey", "in": "header", "name": "X-API-Key"}], (
                method, route.path)
    # The job trigger still documents its own header.
    jobs = spec["paths"]["/internal/jobs/status-check"]["post"]["security"]
    assert [schemes[name]["name"] for requirement in jobs for name in requirement] == [
        "X-Internal-Job-Token"]


# ---------- agents ----------

def test_agents_lists_agents_only_incl_disabled(api, key, make_user, admin):
    make_user(role="agent", name="Binu", email="binu@test.local", is_active=False)
    make_user(role="agent", name="Asha", email="asha@test.local")
    res = api.get("/integrations/agents", headers=H)
    assert res.status_code == 200
    body = res.json()
    assert [(a["name"], a["email"], a["phone"], a["is_active"]) for a in body] == [
        ("Asha", "asha@test.local", None, True),
        ("Binu", "binu@test.local", None, False),
    ]
    assert set(body[0]) == {"id", "name", "phone", "email", "is_active", "employee_code", "created_at"}


# ---------- agents: employee codes (WorkPulse) ----------

def _update_user(user_id, **values):
    db = SessionLocal()
    try:
        db.query(models.User).filter(models.User.id == user_id).update(values)
        db.commit()
    finally:
        db.close()


@pytest.fixture
def coded_agents(api, admin, make_user):
    """Asha (OSK-ANG-0001), Binu (OSK-ANG-0002, disabled) and Chitra (no code).
    The coded ones are made the way admins make them: POST /admin/agents."""
    def create(name, code):
        res = api.post("/admin/agents", headers=admin.headers, json={
            "name": name, "email": f"{name.lower()}@test.local", "employee_code": code})
        assert res.status_code == 200, res.text
        return res.json()["id"]

    asha = create("Asha", "osk-ang-0001")  # stored upper case
    binu = create("Binu", "OSK-ANG-0002")
    set_active(binu, False)
    chitra = make_user(role="agent", name="Chitra", email="chitra@test.local").id
    return SimpleNamespace(asha=asha, binu=binu, chitra=chitra)


def test_agent_shape(api, key, make_user):
    a = make_user(role="agent", name="Asha", email="asha@test.local")
    _update_user(a.id, workpulse_employee_id="OSK-ANG-0001",
                 created_at=datetime(2026, 11, 9, 4, 45, tzinfo=timezone.utc))
    assert agents(api) == [{
        "id": a.id, "name": "Asha", "phone": None, "email": "asha@test.local", "is_active": True,
        "employee_code": "OSK-ANG-0001",
        "created_at": "2026-11-09T10:15:00+05:30",  # India time, like a call's started_at
    }]


def test_agents_carry_their_employee_codes(api, key, coded_agents):
    s = coded_agents
    body = agents(api)
    assert [(a["id"], a["employee_code"], a["is_active"]) for a in body] == [
        (s.asha, "OSK-ANG-0001", True),
        (s.binu, "OSK-ANG-0002", False),
        (s.chitra, None, True),  # no code (a standalone Dialync agent): still listed
    ]
    for a in body:  # stamped on create, returned in India time
        assert datetime.fromisoformat(a["created_at"]).utcoffset() == timedelta(hours=5, minutes=30)


@pytest.mark.parametrize("sent", ["OSK-ANG-0001", "osk-ang-0001", "Osk-Ang-0001", "  osk-ANG-0001\t"])
def test_filter_agents_by_employee_code_in_any_case(api, key, coded_agents, sent):
    assert [(a["id"], a["employee_code"]) for a in agents(api, employee_code=sent)] == [
        (coded_agents.asha, "OSK-ANG-0001")]


def test_employee_code_filter_finds_disabled_agents(api, key, coded_agents):
    [found] = agents(api, employee_code="osk-ang-0002")
    assert (found["id"], found["is_active"]) == (coded_agents.binu, False)


def test_unknown_employee_code_is_an_empty_list(api, key, coded_agents):
    assert agents(api, employee_code="OSK-ANG-9999") == []
    assert agents(api, employee_code="A" * 32) == []  # the longest valid code


def test_employee_code_filter_returns_agents_only(api, key, admin, coded_agents):
    _update_user(admin.id, workpulse_employee_id="OSK-ADM-0001")
    assert agents(api, employee_code="OSK-ADM-0001") == []


@pytest.mark.parametrize("bad, detail", [
    ("", BLANK),
    ("   ", BLANK),
    ("A" * 33, TOO_LONG),
    ("OSK ANG 0001", BAD_CHARACTERS),
    ("OSK/ANG/0001", BAD_CHARACTERS),
    ("OSK-ÄNG-0001", BAD_CHARACTERS),
    ("OSK-ANG-0001,OSK-ANG-0002", BAD_CHARACTERS),  # one code, not a list
])
def test_malformed_employee_code_is_422(api, key, coded_agents, bad, detail):
    res = api.get("/integrations/agents", headers=H, params={"employee_code": bad})
    assert (res.status_code, res.json()) == (422, {"detail": detail})


def test_workpulse_finds_an_agent_by_code_with_its_own_key(api, both_keys, coded_agents):
    [found] = agents(api, headers=WP, employee_code="osk-ang-0001")
    assert (found["id"], found["name"], found["employee_code"]) == (
        coded_agents.asha, "Asha", "OSK-ANG-0001")


def test_list_agents_service_filters_by_code(coded_agents):
    db = SessionLocal()
    try:
        found = integration_service.list_agents(db, employee_code=" osk-ang-0001 ")
        assert [u.id for u in found] == [coded_agents.asha]
        assert len(integration_service.list_agents(db)) == 3
        with pytest.raises(integration_service.ValidationFailed):
            integration_service.list_agents(db, employee_code="OSK ANG")
    finally:
        db.close()


# ---------- calls: shape ----------

def test_call_shape(api, key, agent, fake_storage):
    cid = add_call(agent, "Outgoing", ist(2026, 11, 9, 10, 15), 245, number="09876543210")
    add_recording(cid, f"{cid}.m4a")
    body = calls(api)
    assert body == {
        "items": [{
            "id": cid,
            "agent": {"id": agent.id, "name": "Asha", "phone": None},
            "phone": "+919876543210",
            "phone_raw": "09876543210",
            "type": "outgoing",
            "outcome": "outgoing",
            "started_at": "2026-11-09T10:15:00+05:30",
            "duration_sec": 245,
            "has_recording": True,
            "channel": "phone",
            "contact_name": None,
            "is_group": None,
        }],
        "total": 1, "page": 1, "page_size": 50,
    }
    assert api.get(f"/integrations/calls/{cid}", headers=H).json() == body["items"][0]


def test_invalid_number_has_null_phone(api, key, agent):
    add_call(agent, number="12345")
    [item] = calls(api)["items"]
    assert (item["phone"], item["phone_raw"]) == (None, "12345")


def test_has_recording_only_when_uploaded_with_a_recording(api, key, agent):
    with_audio = add_call(agent, duration=60)
    add_recording(with_audio, f"{with_audio}.m4a")
    flagged_only = add_call(agent, duration=60, status="uploaded")  # no recordings row
    too_large = add_call(agent, duration=60, status="too_large")
    pending = add_call(agent, duration=60)
    missed = add_call(agent, "missed", duration=0)
    got = {c["id"]: c["has_recording"] for c in calls(api)["items"]}
    assert got == {with_audio: True, flagged_only: False, too_large: False,
                   pending: False, missed: False}


# ---------- calls: filters ----------

def test_no_filters_returns_all_calls_newest_first(api, key, sample_calls):
    s = sample_calls.ids
    assert ids(calls(api)) == [s["c5"], s["c4"], s["c3"], s["c2"], s["c1"]]


def test_filter_by_agent_ids(api, key, sample_calls):
    s = sample_calls
    assert ids(calls(api, agent_ids=s.binu.id)) == [s.ids["c5"], s.ids["c4"]]
    both = calls(api, agent_ids=f"{s.asha.id}, {s.binu.id}")
    assert both["total"] == 5


def test_agent_ids_malformed_is_422(api, key, sample_calls):
    assert api.get("/integrations/calls", headers=H, params={"agent_ids": "1,2"}).status_code == 422


def test_empty_agent_ids_returns_nothing(api, key, sample_calls):
    assert calls(api, agent_ids="")["total"] == 0
    assert calls(api, agent_ids=" , ")["total"] == 0


def test_filter_by_phones_any_format_same_result(api, key, agent):
    a = add_call(agent, number="09995817432", started_at=ist(2026, 1, 2))
    b = add_call(agent, number="+91 99958 17432", started_at=ist(2026, 1, 1))
    add_call(agent, number="+919800000001")
    expected = [a, b]
    for fmt in ["09995817432", "9995817432", "+91 99958 17432", "+919995817432"]:
        assert ids(calls(api, phones=fmt)) == expected, fmt
    # Several numbers, mixed formats, invalid ones ignored.
    assert calls(api, phones="9995817432, abc, 098000 00001")["total"] == 3


@pytest.mark.parametrize("phones", ["", "abc", "12345,abc", " , "])
def test_all_invalid_phones_returns_nothing(api, key, agent, phones):
    add_call(agent, number="+919995817432")
    add_call(agent, number="12345")
    assert calls(api, phones=phones) == {"items": [], "total": 0, "page": 1, "page_size": 50}


def test_too_many_filter_values_is_422(api, key):
    many = ",".join(["9995817432"] * 201)
    assert api.get("/integrations/calls", headers=H, params={"phones": many}).status_code == 422


def test_date_range_is_inclusive_in_ist(api, key, agent):
    first = add_call(agent, started_at=ist(2026, 1, 10, 0, 0))        # start of the 10th
    last = add_call(agent, started_at=ist(2026, 1, 14, 23, 59))       # end of the 14th
    before = add_call(agent, started_at=ist(2026, 1, 9, 23, 59))
    after = add_call(agent, started_at=ist(2026, 1, 15, 0, 0))
    # 20:00 UTC on the 14th is 01:30 IST on the 15th: the 15th, not the 14th.
    utc_evening = add_call(agent, started_at=datetime(2026, 1, 14, 20, 0, tzinfo=timezone.utc))
    # 19:00 UTC on the 9th is 00:30 IST on the 10th: inside.
    utc_late = add_call(agent, started_at=datetime(2026, 1, 9, 19, 0, tzinfo=timezone.utc))

    got = set(ids(calls(api, date_from="2026-01-10", date_to="2026-01-14")))
    assert got == {first, last, utc_late}
    assert set(ids(calls(api, date_from="2026-01-15"))) == {after, utc_evening}
    assert set(ids(calls(api, date_to="2026-01-09"))) == {before}
    assert set(ids(calls(api, date_from="2026-01-14", date_to="2026-01-14"))) == {last}


@pytest.mark.parametrize("params", [
    {"date_from": "2026-01-15", "date_to": "2026-01-14"},
    {"date_from": "15-01-2026"},
    {"date_to": "yesterday"},
])
def test_bad_dates_are_422(api, key, params):
    assert api.get("/integrations/calls", headers=H, params=params).status_code == 422


def test_filter_by_call_type(api, key, agent):
    inc = add_call(agent, "incoming")
    out = add_call(agent, " Outgoing ")
    mis = add_call(agent, "MISSED", duration=0)
    rej = add_call(agent, "rejected", duration=0)
    add_call(agent, "blocked", duration=0)
    for t, expected in [("incoming", inc), ("outgoing", out), ("missed", mis), ("rejected", rej)]:
        assert ids(calls(api, call_type=t)) == [expected], t
    assert calls(api)["total"] == 5  # no call_type: every type


@pytest.mark.parametrize("bad", ["blocked", "Incoming", "all", ""])
def test_unknown_call_type_is_422(api, key, bad):
    assert api.get("/integrations/calls", headers=H, params={"call_type": bad}).status_code == 422


def test_filters_combine(api, key, sample_calls):
    s = sample_calls
    body = calls(api, agent_ids=s.asha.id, call_type="incoming", date_from="2026-01-11",
                 date_to="2026-01-11", phones="9800000002")
    assert ids(body) == [s.ids["c2"]]


# ---------- calls: paging and order ----------

def test_pagination_and_total(api, key, agent):
    made = [add_call(agent, started_at=ist(2026, 1, 1) + timedelta(minutes=i)) for i in range(7)]
    newest_first = list(reversed(made))
    p1 = calls(api, page_size=3)
    p2 = calls(api, page=2, page_size=3)
    p3 = calls(api, page=3, page_size=3)
    p4 = calls(api, page=4, page_size=3)
    assert [p["total"] for p in (p1, p2, p3, p4)] == [7, 7, 7, 7]
    assert ids(p1) + ids(p2) + ids(p3) == newest_first
    assert (p2["page"], p2["page_size"]) == (2, 3)
    assert p4["items"] == []


def test_same_start_time_has_stable_order(api, key, agent):
    t = ist(2026, 1, 1, 9, 0)
    made = sorted(add_call(agent, started_at=t) for _ in range(4))
    got = ids(calls(api, page_size=2)) + ids(calls(api, page=2, page_size=2))
    assert got == made  # tie broken by id, so no call repeats or goes missing across pages


@pytest.mark.parametrize("params", [{"page": 0}, {"page_size": 0}, {"page_size": 201}])
def test_paging_limits_are_422(api, key, params):
    assert api.get("/integrations/calls", headers=H, params=params).status_code == 422


# ---------- single call ----------

def test_single_call_404(api, key):
    res = api.get(f"/integrations/calls/{CALL_A}", headers=H)
    assert res.status_code == 404


def test_single_call_malformed_id_is_422(api, key):
    assert api.get("/integrations/calls/123", headers=H).status_code == 422


# ---------- recording links ----------

class PresigningStorage:
    """Wraps the fake storage, adding presigned URLs like S3 makes."""

    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def presigned_url(self, key, expires_in):
        return f"https://storage.example/{key}?X-Amz-Expires={expires_in}&sig=abc"


def test_recording_url_presigned_when_storage_can(api, key, agent, fake_storage, monkeypatch):
    from app import storage
    cid = add_call(agent)
    add_recording(cid, f"{cid}.m4a")
    fake_storage.files[f"{cid}.m4a"] = (b"audio", "audio/mp4")
    monkeypatch.setattr(storage, "get_storage", lambda: PresigningStorage(fake_storage))
    res = api.get(f"/integrations/calls/{cid}/recording-url", headers=H)
    assert res.status_code == 200
    assert res.json() == {
        "url": f"https://storage.example/{cid}.m4a?X-Amz-Expires=300&sig=abc",
        "expires_in": 300,
        "content_type": "audio/mp4",
    }


def test_recording_url_falls_back_to_signed_link(api, key, agent, fake_storage):
    cid = add_call(agent)
    add_recording(cid, f"{cid}.m4a")
    fake_storage.files[f"{cid}.m4a"] = (b"audio-bytes", "audio/mp4")
    body = api.get(f"/integrations/calls/{cid}/recording-url", headers=H).json()
    assert body["expires_in"] == 300
    url = urlsplit(body["url"])
    assert url.path == f"/integrations/recordings/{cid}"
    # The link plays without any key or login: that's its point.
    res = api.get(f"{url.path}?{url.query}")
    assert res.status_code == 200
    assert res.content == b"audio-bytes"
    assert res.headers["content-type"] == "audio/mp4"


def test_recording_url_404s(api, key, agent, fake_storage):
    # No such call.
    assert api.get(f"/integrations/calls/{CALL_A}/recording-url", headers=H).status_code == 404
    # Calls that have no playable recording.
    for status in ("pending", "too_large", "not_found", "not_needed"):
        cid = add_call(agent, status=status)
        res = api.get(f"/integrations/calls/{cid}/recording-url", headers=H)
        assert res.status_code == 404, status
    # Marked uploaded but no recording row.
    cid = add_call(agent, status="uploaded")
    assert api.get(f"/integrations/calls/{cid}/recording-url", headers=H).status_code == 404
    # Recording row, but the file is gone from storage.
    cid = add_call(agent)
    add_recording(cid, f"{cid}.m4a")
    res = api.get(f"/integrations/calls/{cid}/recording-url", headers=H)
    assert (res.status_code, res.json()["detail"]) == (404, "File missing")


def test_recording_url_malformed_id_is_422(api, key):
    assert api.get("/integrations/calls/abc/recording-url", headers=H).status_code == 422


def _recorded_call(agent, fake_storage):
    cid = add_call(agent)
    add_recording(cid, f"{cid}.m4a")
    fake_storage.files[f"{cid}.m4a"] = (b"audio", "audio/mp4")
    return cid


def test_signed_link_rejects_bad_tokens(api, key, agent, fake_storage):
    cid = _recorded_call(agent, fake_storage)
    other = _recorded_call(agent, fake_storage)
    good = integration_service.recording_token(cid)
    expired = integration_service.recording_token(
        cid, now=datetime.now(timezone.utc) - timedelta(seconds=301))
    tampered = good[:-2] + ("AA" if good[-2:] != "AA" else "BB")
    login_jwt = create_token(user_id=agent.id, role="admin")
    forged = jwt.encode({"sub": cid, "aud": "integration-recording",
                         "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                        "test-secret-key", algorithm="HS256")  # signed with SECRET_KEY
    no_exp = jwt.encode({"sub": cid, "aud": "integration-recording"},
                        integration_service._link_secret(), algorithm="HS256")

    path = f"/integrations/recordings/{cid}"
    assert api.get(path, params={"token": good}).status_code == 200
    for bad in (None, "", expired, tampered, login_jwt, forged, no_exp):
        assert api.get(path, params={"token": bad} if bad is not None else {}).status_code == 401
    # A token for one call doesn't open another.
    assert api.get(f"/integrations/recordings/{other}", params={"token": good}).status_code == 401


def test_rotating_the_key_kills_issued_links(api, key, agent, fake_storage, monkeypatch):
    cid = _recorded_call(agent, fake_storage)
    token = integration_service.recording_token(cid)
    _set_key(monkeypatch, KEY + "-rotated")
    assert api.get(f"/integrations/recordings/{cid}", params={"token": token}).status_code == 401


def test_signed_link_does_not_unlock_admin_routes(api, key, agent, fake_storage):
    cid = _recorded_call(agent, fake_storage)
    token = integration_service.recording_token(cid)
    res = api.get(f"/admin/calls/{cid}/recording", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 401


def test_crm_links_are_unchanged(api, key, agent, fake_storage):
    """No kid header, and the key derivation links always had: links issued
    before WorkPulse had a key still play."""
    cid = _recorded_call(agent, fake_storage)
    assert "kid" not in jwt.get_unverified_header(integration_service.recording_token(cid))
    original_secret = hmac.new(KEY.encode(), b"dialync-recording-link-v1", hashlib.sha256).hexdigest()
    earlier = jwt.encode({"sub": cid, "aud": "integration-recording",
                          "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                         original_secret, algorithm="HS256")
    assert api.get(f"/integrations/recordings/{cid}", params={"token": earlier}).status_code == 200


def test_workpulse_recording_link_needs_only_its_own_key(api, monkeypatch, agent, fake_storage):
    """Storage that can't presign: the fallback link is signed for WorkPulse,
    so it is issued, and plays, with no CRM key configured at all."""
    _set_keys(monkeypatch, workpulse=WP_KEY, workpulse_recordings=True)
    _map_to_workpulse(agent)
    cid = _recorded_call(agent, fake_storage)
    res = api.get(f"/integrations/calls/{cid}/recording-url", headers=WP)
    assert res.status_code == 200, res.text
    assert (res.json()["expires_in"], res.json()["content_type"]) == (300, "audio/mp4")
    url = urlsplit(res.json()["url"])
    assert url.path == f"/integrations/recordings/{cid}"
    played = api.get(f"{url.path}?{url.query}")  # no key, no login: the link is the credential
    assert (played.status_code, played.content) == (200, b"audio")


def test_workpulse_gets_presigned_urls_with_only_its_own_key(api, monkeypatch, agent, fake_storage):
    from app import storage
    _set_keys(monkeypatch, workpulse=WP_KEY, workpulse_recordings=True)
    _map_to_workpulse(agent)
    cid = _recorded_call(agent, fake_storage)
    monkeypatch.setattr(storage, "get_storage", lambda: PresigningStorage(fake_storage))
    res = api.get(f"/integrations/calls/{cid}/recording-url", headers=WP)
    assert res.status_code == 200
    assert res.json()["url"] == f"https://storage.example/{cid}.m4a?X-Amz-Expires=300&sig=abc"


def test_workpulse_links_follow_the_link_rules(api, monkeypatch, agent, fake_storage):
    """WorkPulse's links work like the CRM's: one call, 300 s, and a key only
    Dialync can derive. Forged, expired or misdirected tokens are refused."""
    _set_keys(monkeypatch, crm=KEY, workpulse=WP_KEY, workpulse_recordings=True)
    cid = _recorded_call(agent, fake_storage)
    other = _recorded_call(agent, fake_storage)
    wp = config.INTEGRATION_WORKPULSE
    now = datetime.now(timezone.utc)
    good = integration_service.recording_token(cid, client=wp)
    nearly_expired = integration_service.recording_token(cid, now=now - timedelta(seconds=290), client=wp)
    expired = integration_service.recording_token(cid, now=now - timedelta(seconds=301), client=wp)
    tampered = good[:-2] + ("AA" if good[-2:] != "AA" else "BB")
    claims = {"sub": cid, "aud": "integration-recording", "exp": now + timedelta(minutes=5)}
    wp_secret = integration_service._link_secret(wp)
    forged = [
        jwt.encode(claims, integration_service._link_secret(), algorithm="HS256",
                   headers={"kid": wp}),                                          # the CRM's link key
        jwt.encode(claims, wp_secret, algorithm="HS256"),                          # no kid: checked as the CRM's
        jwt.encode(claims, WP_KEY, algorithm="HS256", headers={"kid": wp}),        # the API key itself
        jwt.encode(claims, "test-secret-key", algorithm="HS256", headers={"kid": wp}),  # SECRET_KEY
        jwt.encode(claims, wp_secret, algorithm="HS256", headers={"kid": "erp"}),       # unknown client
        jwt.encode(claims, wp_secret, algorithm="HS256", headers={"kid": [wp]}),        # kid not a string
        jwt.encode({**claims, "aud": "other"}, wp_secret, algorithm="HS256", headers={"kid": wp}),
        jwt.encode({"sub": cid, "aud": "integration-recording"}, wp_secret, algorithm="HS256",
                   headers={"kid": wp}),                                          # no expiry
    ]
    path = f"/integrations/recordings/{cid}"
    assert jwt.get_unverified_header(good)["kid"] == wp
    for ok in (good, nearly_expired):
        assert api.get(path, params={"token": ok}).status_code == 200
    for bad in (expired, tampered, *forged):
        assert api.get(path, params={"token": bad}).status_code == 401
    # A link for one call doesn't open another.
    assert api.get(f"/integrations/recordings/{other}", params={"token": good}).status_code == 401


def test_rotating_a_key_kills_only_that_clients_links(api, monkeypatch, agent, fake_storage):
    _set_keys(monkeypatch, crm=KEY, workpulse=WP_KEY, workpulse_recordings=True)
    cid = _recorded_call(agent, fake_storage)
    crm_link = integration_service.recording_token(cid)
    wp_link = integration_service.recording_token(cid, client=config.INTEGRATION_WORKPULSE)
    path = f"/integrations/recordings/{cid}"

    _set_keys(monkeypatch, crm=KEY, workpulse=WP_KEY + "-rotated", workpulse_recordings=True)
    assert api.get(path, params={"token": wp_link}).status_code == 401
    assert api.get(path, params={"token": crm_link}).status_code == 200

    _set_keys(monkeypatch, crm=KEY + "-rotated", workpulse=WP_KEY, workpulse_recordings=True)
    assert api.get(path, params={"token": crm_link}).status_code == 401
    assert api.get(path, params={"token": wp_link}).status_code == 200


def test_turning_workpulse_recording_access_off_stops_its_links(api, monkeypatch, agent, fake_storage):
    _set_keys(monkeypatch, crm=KEY, workpulse=WP_KEY, workpulse_recordings=True)
    cid = _recorded_call(agent, fake_storage)
    wp_link = integration_service.recording_token(cid, client=config.INTEGRATION_WORKPULSE)
    crm_link = integration_service.recording_token(cid)
    path = f"/integrations/recordings/{cid}"

    _set_keys(monkeypatch, crm=KEY, workpulse=WP_KEY, workpulse_recordings=False)
    assert api.get(path, params={"token": wp_link}).status_code == 401
    assert api.get(path, params={"token": crm_link}).status_code == 200
    assert api.get(f"/integrations/calls/{cid}/recording-url", headers=WP).status_code == 403


# ---------- service, without HTTP ----------

def test_service_is_usable_directly(key, sample_calls):
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        q = integration_service.CallQuery.from_params(phones="098000 00004")
        rows, total = integration_service.list_calls(db, q)
        assert total == 1 and rows[0].call.id == sample_calls.ids["c4"]
        with pytest.raises(integration_service.ValidationFailed):
            integration_service.CallQuery(call_type="voicemail")
    finally:
        db.close()


# ---------- channels ----------

@pytest.fixture
def mixed(agent):
    phone = add_call(agent, "outgoing", ist(2026, 11, 9, 10), 60, number="09876543210", contact_name="Ravi")
    wa = add_call(agent, "incoming", ist(2026, 11, 9, 11), 90, number="918943379345", contact_name="Asha",
                  channel="whatsapp", client_key="w1", source="notification")
    cube = add_call(agent, "unknown", ist(2026, 11, 9, 12), 30, number=None,
                    channel="whatsapp", client_key="w2", source="cube")
    return phone, wa, cube


def test_call_items_carry_channel_and_contact_name(api, key, mixed):
    phone, wa, cube = mixed
    items = {c["id"]: c for c in calls(api)["items"]}
    assert (items[phone]["channel"], items[phone]["contact_name"]) == ("phone", "Ravi")
    assert (items[wa]["channel"], items[wa]["contact_name"], items[wa]["phone"]) == (
        "whatsapp", "Asha", "+918943379345")
    assert (items[cube]["channel"], items[cube]["type"], items[cube]["phone"]) == ("whatsapp", "unknown", None)
    assert api.get(f"/integrations/calls/{wa}", headers=H).json()["channel"] == "whatsapp"


def test_channel_filter_defaults_to_both(api, key, mixed):
    phone, wa, cube = mixed
    assert set(ids(calls(api))) == {phone, wa, cube}
    assert ids(calls(api, channel="phone")) == [phone]
    assert set(ids(calls(api, channel="whatsapp"))) == {wa, cube}
    # Combines with the other filters: a lead's number matches across channels.
    assert ids(calls(api, channel="whatsapp", phones="8943379345")) == [wa]
    assert ids(calls(api, phones="+91 89433 79345")) == [wa]
    assert ids(calls(api, call_type="unknown")) == [cube]


@pytest.mark.parametrize("params", [{"channel": "sms"}, {"channel": "PHONE"}, {"call_type": "voicemail"}])
def test_bad_channel_or_type_is_422(api, key, mixed, params):
    assert api.get("/integrations/calls", headers=H, params=params).status_code == 422


def test_call_query_rejects_unknown_channel():
    from app.services.errors import ValidationFailed
    with pytest.raises(ValidationFailed):
        integration_service.CallQuery(channel="sms")
