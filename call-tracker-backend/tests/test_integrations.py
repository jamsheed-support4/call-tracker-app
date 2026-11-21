"""/integrations/*: the read-only CRM API (X-API-Key), its filters, paging,
response shape and recording links."""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import pytest
from jose import jwt

from app.core import config
from app.core.security import create_token
from app.services import integration_service
from conftest import add_call, add_recording, ist

KEY = "test-integration-key-0123456789abcdef"
H = {"X-API-Key": KEY}
CALL_A = "11111111-1111-1111-1111-111111111111"


def _set_key(monkeypatch, value):
    monkeypatch.setattr(config, "integration_settings",
                        config.IntegrationSettings(integration_api_key=value, _env_file=None))


@pytest.fixture
def key(monkeypatch):
    _set_key(monkeypatch, KEY)


def calls(api, **params):
    res = api.get("/integrations/calls", headers=H, params=params)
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
    assert set(body[0]) == {"id", "name", "phone", "email", "is_active"}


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
