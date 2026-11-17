"""/admin/alerts* and /admin/agents/{id}/status-history."""
from datetime import date, datetime, time, timedelta

import pytest

from app import models
from app.core.constants import IST
from app.db.session import SessionLocal
from app.services import status_check_service as job
from conftest import add_device, bearer, legacy_agent_token

MON = date(2026, 11, 16)


def at(day, h, m=0):
    return datetime.combine(day, time(h, m), IST)


def add_alert(agent_id, type="agent_offline", created=None, resolved=None, read=None, title="x"):
    s = SessionLocal()
    a = models.Alert(agent_id=agent_id, type=type, severity="medium", title=title,
                     created_at=created or at(MON, 10), resolved_at=resolved, read_at=read)
    s.add(a)
    s.commit()
    alert_id = a.id
    s.close()
    return alert_id


@pytest.fixture
def two_agents(make_user):
    asha = make_user(role="agent", name="Asha")
    binu = make_user(role="agent", name="Binu")
    return asha, binu


ENDPOINTS = [
    ("GET", "/admin/alerts"), ("GET", "/admin/alerts/unread-count"),
    ("POST", "/admin/alerts/read-all"),
    ("POST", "/admin/alerts/00000000-0000-0000-0000-000000000000/read"),
    ("GET", "/admin/agents/00000000-0000-0000-0000-000000000000/status-history"),
]


@pytest.mark.parametrize("method,path", ENDPOINTS)
def test_admin_only(api, make_user, method, path):
    assert api.request(method, path).status_code == 401
    agent = make_user(role="agent")
    assert api.request(method, path, headers=bearer(legacy_agent_token(agent.id))).status_code == 403


def test_list_open_resolved_all_newest_first(api, admin, two_agents):
    asha, binu = two_agents
    a1 = add_alert(asha.id, created=at(MON, 10))
    a2 = add_alert(binu.id, type="never_synced", created=at(MON, 11))
    a3 = add_alert(asha.id, type="frequent_offline", created=at(MON, 9), resolved=at(MON, 18))

    def ids(**params):
        res = api.get("/admin/alerts", headers=admin.headers, params=params)
        assert res.status_code == 200, res.text
        return [x["id"] for x in res.json()["items"]], res.json()

    assert ids()[0] == [a2, a1]  # default: open
    assert ids(status="resolved")[0] == [a3]
    assert ids(status="all")[0] == [a2, a1, a3]
    assert ids(status="all", agent_id=asha.id)[0] == [a1, a3]
    assert ids(status="all", **{"from": at(MON, 9, 30).isoformat(), "to": at(MON, 10, 30).isoformat()})[0] == [a1]
    page, body = ids(status="all", limit=1, offset=1)
    assert (page, body["total"], body["unread"]) == ([a1], 3, 2)
    item = ids()[1]["items"][0]
    assert (item["agent_name"], item["type"], item["severity"]) == ("Binu", "never_synced", "medium")
    assert datetime.fromisoformat(item["created_at"]).utcoffset() == timedelta(hours=5, minutes=30)


def test_bad_filters_are_422(api, admin):
    for params in ({"status": "nope"}, {"limit": 0}, {"limit": 201}, {"offset": -1}, {"agent_id": "x"}):
        assert api.get("/admin/alerts", headers=admin.headers, params=params).status_code == 422


def test_unread_count_and_read(api, admin, two_agents):
    asha, binu = two_agents
    a1 = add_alert(asha.id)
    add_alert(binu.id)
    add_alert(asha.id, type="frequent_offline", resolved=at(MON, 18))  # resolved: not counted
    count = lambda: api.get("/admin/alerts/unread-count", headers=admin.headers).json()["unread"]
    assert count() == 2

    res = api.post(f"/admin/alerts/{a1}/read", headers=admin.headers)
    assert (res.status_code, res.json()) == (200, {"unread": 1})
    first_read = SessionLocal().get(models.Alert, a1).read_at
    api.post(f"/admin/alerts/{a1}/read", headers=admin.headers)  # again: keeps the first time
    assert SessionLocal().get(models.Alert, a1).read_at == first_read

    assert api.post("/admin/alerts/read-all", headers=admin.headers).json() == {"unread": 0}
    assert count() == 0


def test_read_unknown_alert_is_404(api, admin):
    res = api.post("/admin/alerts/00000000-0000-0000-0000-000000000000/read", headers=admin.headers)
    assert res.status_code == 404
    assert api.post("/admin/alerts/not-a-uuid/read", headers=admin.headers).status_code == 422


# ---------- status history ----------

def test_status_history(api, admin, make_user, frozen_clock):
    a = make_user(role="agent", name="Asha")
    device = add_device(a.id, last_synced_at=at(MON, 9, 0))
    db = SessionLocal()
    try:
        job.run_status_check(db, at(MON, 9, 45))
        job.run_status_check(db, at(MON, 10, 15))
    finally:
        db.close()
    frozen_clock(at(MON, 10, 30))

    res = api.get(f"/admin/agents/{a.id}/status-history", headers=admin.headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["agent_id"] == a.id
    assert datetime.fromisoformat(body["end"]) == at(MON, 10, 30)
    assert datetime.fromisoformat(body["start"]) == at(MON, 10, 30) - timedelta(days=7)
    [ep] = body["episodes"]
    assert (datetime.fromisoformat(ep["started_at"]), ep["ended_at"], ep["duration_minutes"]) == (
        at(MON, 9, 0), None, 45)  # open: office minutes so far (09:45-10:30)
    assert [(datetime.fromisoformat(c["slot_at"]), c["status"]) for c in body["checks"]] == [
        (at(MON, 9, 45), "offline"), (at(MON, 10, 15), "offline")]

    # A window before any of it.
    res = api.get(f"/admin/agents/{a.id}/status-history", headers=admin.headers,
                  params={"from": "2026-11-10T00:00:00", "to": "2026-11-11T00:00:00"})
    assert (res.json()["episodes"], res.json()["checks"]) == ([], [])
    assert device


def test_status_history_errors(api, admin, make_user):
    a = make_user(role="agent")
    url = f"/admin/agents/{a.id}/status-history"
    assert api.get(url, headers=admin.headers,
                   params={"from": "2026-11-12T00:00:00", "to": "2026-11-11T00:00:00"}).status_code == 422
    assert api.get(url, headers=admin.headers,
                   params={"from": "2026-01-01T00:00:00", "to": "2026-11-11T00:00:00"}).status_code == 422
    assert api.get("/admin/agents/00000000-0000-0000-0000-000000000000/status-history",
                   headers=admin.headers).status_code == 404
    admin_url = f"/admin/agents/{admin.id}/status-history"  # not an agent
    assert api.get(admin_url, headers=admin.headers).status_code == 404


def test_deleting_an_agent_without_calls_takes_its_status_rows(api, admin, make_user):
    a = make_user(role="agent", name="Asha")
    add_device(a.id, last_synced_at=at(MON, 9, 0))
    db = SessionLocal()
    try:
        job.run_status_check(db, at(MON, 9, 45))
        assert db.query(models.Alert).count() == 1
    finally:
        db.close()
    assert api.delete(f"/admin/agents/{a.id}", headers=admin.headers).status_code == 200
    db = SessionLocal()
    try:
        assert (db.query(models.Alert).count(), db.query(models.AgentOfflineEpisode).count(),
                db.query(models.AgentStatusCheck).count()) == (0, 0, 0)
    finally:
        db.close()
