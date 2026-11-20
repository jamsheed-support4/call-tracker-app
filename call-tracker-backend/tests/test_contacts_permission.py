"""contacts_permission: app v1.3.3+ reports in /sync/heartbeat whether it may
read contacts; it is stored on the active device and shown per agent on
/admin/health (with a contacts_permission_missing issue when False). It never
affects Online/Offline."""
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone

import pytest

from app import models
from app.core.constants import IST
from app.db.session import SessionLocal
from app.services.health_issues import IssueInput, build_issues
from conftest import add_device

MON = date(2026, 11, 16)
IN_OFFICE = datetime.combine(MON, time(12, 0), IST)


def device(device_id):
    db = SessionLocal()
    try:
        return db.get(models.Device, device_id)
    finally:
        db.close()


def heartbeat(api, agent, **body):
    res = api.post("/sync/heartbeat", headers=agent.headers, json=body)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "ok"


def health(api, admin):
    res = api.get("/admin/health", headers=admin.headers)
    assert res.status_code == 200, res.text
    return {a["name"]: a for a in res.json()["agents"]}


def issue_codes(h):
    return [i["code"] for i in h["issues"]]


# ---------- heartbeat ----------

@pytest.mark.parametrize("value", [True, False])
def test_heartbeat_stores_contacts_permission(api, agent, value):
    heartbeat(api, agent, recording_sources={"phone_calls": "dialer"}, contacts_permission=value)
    assert device(agent.device_id).contacts_permission is value


def test_older_app_without_the_field_leaves_it_unknown(api, agent):
    heartbeat(api, agent, recording_sources={"phone_calls": "dialer"}, app_version="1.3.2")
    assert device(agent.device_id).contacts_permission is None
    assert api.post("/sync/heartbeat", headers=agent.headers).status_code == 200  # no body at all
    assert device(agent.device_id).contacts_permission is None


def test_not_resent_keeps_the_stored_value_and_a_new_report_replaces_it(api, agent):
    heartbeat(api, agent, contacts_permission=False)
    heartbeat(api, agent, recording_sources={"phone_calls": "dialer"})  # not reported: kept
    assert device(agent.device_id).contacts_permission is False
    heartbeat(api, agent, contacts_permission=True)  # granted in the dialog: the next heartbeat says so
    assert device(agent.device_id).contacts_permission is True


@pytest.mark.parametrize("bad", ["yes", "true", 1, 0, [True], {"granted": True}])
def test_invalid_value_is_ignored_never_a_422(api, agent, bad, caplog):
    heartbeat(api, agent, contacts_permission=True)
    before = device(agent.device_id).last_synced_at
    with caplog.at_level("WARNING"):
        heartbeat(api, agent, contacts_permission=bad, app_version="1.3.3")
    row = device(agent.device_id)
    assert row.contacts_permission is True       # the bad report is ignored
    assert row.app_version == "1.3.3"            # the rest of the heartbeat still counts
    assert row.last_synced_at > before
    assert "Ignoring invalid contacts_permission" in caplog.text


def test_only_the_active_device_is_updated(api, agent):
    old = add_device(agent.id, contacts_permission=True, deactivated_at=datetime.now(timezone.utc))
    heartbeat(api, agent, contacts_permission=False)
    assert device(old).contacts_permission is True
    assert device(agent.device_id).contacts_permission is False


# ---------- /admin/health ----------

def test_health_returns_it_per_agent(api, admin, new_agent):
    granted, missing, unknown = new_agent(name="Granted"), new_agent(name="Missing"), new_agent(name="Unknown")
    heartbeat(api, granted, contacts_permission=True)
    heartbeat(api, missing, contacts_permission=False)
    heartbeat(api, unknown, app_version="1.3.2")
    h = health(api, admin)
    assert (h["Granted"]["contacts_permission"], h["Missing"]["contacts_permission"],
            h["Unknown"]["contacts_permission"]) == (True, False, None)
    assert "contacts_permission_missing" in issue_codes(h["Missing"])
    assert "contacts_permission_missing" not in issue_codes(h["Granted"])
    assert "contacts_permission_missing" not in issue_codes(h["Unknown"])  # unknown is not a problem


def test_health_uses_the_active_phone_only(api, admin, agent):
    heartbeat(api, agent, app_version="1.3.2")
    add_device(agent.id, contacts_permission=False, deactivated_at=datetime.now(timezone.utc))
    [h] = health(api, admin).values()
    assert h["contacts_permission"] is None


@pytest.mark.parametrize("value", [True, False, None])
def test_contacts_permission_never_affects_status(api, admin, agent, frozen_clock, value):
    frozen_clock(IN_OFFICE)
    body = {} if value is None else {"contacts_permission": value}
    heartbeat(api, agent, **body)
    [h] = health(api, admin).values()
    assert (h["status"], h["app_active"]) == ("online", True)

    frozen_clock(IN_OFFICE + timedelta(hours=2))  # no heartbeat for 2 h in office hours
    [h] = health(api, admin).values()
    assert h["status"] == "offline"
    assert h["contacts_permission"] is value


# ---------- the issue ----------

OK = IssueInput(
    status="online", last_seen_at=IN_OFFICE - timedelta(minutes=5), agent_created_at=IN_OFFICE - timedelta(days=30),
    offline_count_today=0, offline_minutes_today=0, days=7,
    answered_calls=10, recordings=10, missing=0, phone_calls_any=12, too_large=0,
    whatsapp_calls_any=3, whatsapp_uploaded_any=2,
    recording_sources={"phone_calls": "dialer", "whatsapp_tracking": True, "whatsapp_recording": True,
                       "notification_access": True, "whatsapp_notifications_suspect": False},
    app_version="1.4.0",
)


def test_missing_contacts_is_a_medium_issue():
    [i] = build_issues(replace(OK, contacts_permission=False), IN_OFFICE)
    assert (i.code, i.severity, i.title) == ("contacts_permission_missing", "medium", "Contacts access is missing")
    assert "Contacts" in i.fix
    assert build_issues(replace(OK, contacts_permission=True), IN_OFFICE) == []
    assert build_issues(replace(OK, contacts_permission=None), IN_OFFICE) == []
