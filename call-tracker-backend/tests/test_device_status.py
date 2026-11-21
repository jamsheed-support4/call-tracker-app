"""device_status: app v1.3.3+ reports in /sync/heartbeat its version / build,
the Android version, manufacturer, model and a set of permissions. It is
stored on the active device and shown per agent on /admin/health (with
missing_permissions and a permissions_missing issue). Older apps don't send
it: stored values are kept / stay NULL. It never affects Online/Offline."""
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone

import pytest

from app import models
from app.core.constants import IST
from app.db.session import SessionLocal
from app.services.health_issues import IssueInput, build_issues, missing_permission_keys
from conftest import add_device

MON = date(2026, 11, 16)
IN_OFFICE = datetime.combine(MON, time(12, 0), IST)

STATUS = {
    "app_version": "1.3.4", "app_build": 8,
    "android_version": "14", "sdk_int": 34,
    "manufacturer": "samsung", "model": "SM-A156E",
    "permissions": {"call_log": True, "contacts": True, "all_files_access": True,
                    "battery_unrestricted": False, "notification_listener": True, "cube_installed": True},
}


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


# ---------- heartbeat ----------

def test_new_heartbeat_stores_everything(api, agent, frozen_clock):
    frozen_clock(IN_OFFICE)
    heartbeat(api, agent, recording_sources={"phone_calls": "dialer"}, device_status=STATUS)
    d = device(agent.device_id)
    assert (d.app_version, d.app_build, d.android_version, d.sdk_int, d.manufacturer, d.model) == \
        ("1.3.4", 8, "14", 34, "samsung", "SM-A156E")
    assert d.permissions == STATUS["permissions"]
    assert d.device_status_at == IN_OFFICE
    assert d.contacts_permission is True  # filled from permissions.contacts


def test_old_heartbeat_without_device_status_keeps_null(api, agent):
    heartbeat(api, agent, recording_sources={"phone_calls": "dialer"}, app_version="1.3.3",
              contacts_permission=False)
    assert api.post("/sync/heartbeat", headers=agent.headers).status_code == 200  # no body at all
    d = device(agent.device_id)
    assert (d.app_build, d.sdk_int, d.manufacturer, d.permissions, d.device_status_at) == (None,) * 5
    assert (d.app_version, d.contacts_permission) == ("1.3.3", False)  # the old fields still work


def test_not_resent_keeps_the_stored_values(api, agent):
    heartbeat(api, agent, device_status=STATUS)
    at = device(agent.device_id).device_status_at
    heartbeat(api, agent, app_version="1.3.4")  # an older-style heartbeat in between
    d = device(agent.device_id)
    assert (d.model, d.sdk_int, d.permissions, d.device_status_at) == ("SM-A156E", 34, STATUS["permissions"], at)


def test_a_new_report_replaces_the_permission_set_and_keeps_unsent_fields(api, agent):
    heartbeat(api, agent, device_status=STATUS)
    heartbeat(api, agent, device_status={"app_version": "1.3.5", "permissions": {"call_log": False}})
    d = device(agent.device_id)
    assert d.permissions == {"call_log": False}
    assert (d.app_version, d.app_build, d.model) == ("1.3.5", 8, "SM-A156E")
    assert d.contacts_permission is True  # contacts not in this report: kept


def test_unknown_permission_keys_are_stored(api, agent):
    perms = {"call_log": True, "exact_alarms": False, "future.thing-2": True}
    heartbeat(api, agent, device_status={"permissions": perms, "some_new_field": "x"})
    assert device(agent.device_id).permissions == perms


def test_device_status_app_version_wins_over_the_top_level_one(api, agent):
    heartbeat(api, agent, app_version="1.3.3", device_status={"app_version": "1.3.4"})
    assert device(agent.device_id).app_version == "1.3.4"


def test_permissions_contacts_fills_contacts_permission(api, agent):
    heartbeat(api, agent, contacts_permission=True, device_status={"permissions": {"contacts": False}})
    assert device(agent.device_id).contacts_permission is False


@pytest.mark.parametrize("bad", ["yes", 1, [STATUS], True])
def test_device_status_that_is_not_an_object_is_ignored(api, agent, bad, caplog):
    heartbeat(api, agent, device_status=STATUS)
    with caplog.at_level("WARNING"):
        heartbeat(api, agent, device_status=bad, app_version="1.3.5")
    d = device(agent.device_id)
    assert d.permissions == STATUS["permissions"]
    assert d.app_version == "1.3.5"  # the rest of the heartbeat still counts
    assert "Ignoring invalid device_status" in caplog.text


def test_invalid_fields_are_ignored_one_by_one_never_a_422(api, agent, caplog):
    heartbeat(api, agent, device_status=STATUS)
    with caplog.at_level("WARNING"):
        heartbeat(api, agent, device_status={
            "app_version": 134, "app_build": "8", "sdk_int": True, "android_version": "",
            "manufacturer": "x" * 200, "model": "SM-A556E",
            "permissions": {"call_log": "yes", "contacts": False, "": True},
        })
    d = device(agent.device_id)
    assert (d.app_version, d.app_build, d.sdk_int, d.android_version, d.manufacturer) == \
        ("1.3.4", 8, 34, "14", "samsung")  # invalid: kept
    assert d.model == "SM-A556E"
    assert d.permissions == {"contacts": False}  # only the valid entry
    assert d.contacts_permission is False
    assert "Ignoring invalid device_status" in caplog.text


def test_permissions_with_nothing_valid_are_not_reported(api, agent):
    heartbeat(api, agent, device_status=STATUS)
    heartbeat(api, agent, device_status={"permissions": {"call_log": "granted"}})
    assert device(agent.device_id).permissions == STATUS["permissions"]


def test_only_the_active_device_is_updated(api, agent):
    old = add_device(agent.id, model="Old phone", deactivated_at=datetime.now(timezone.utc))
    heartbeat(api, agent, device_status=STATUS)
    assert (device(old).model, device(old).permissions) == ("Old phone", None)
    assert device(agent.device_id).model == "SM-A156E"


# ---------- /admin/health ----------

def test_health_returns_device_status_and_missing_permissions(api, admin, new_agent):
    new, old = new_agent(name="New"), new_agent(name="Old")
    heartbeat(api, new, device_status=STATUS)
    heartbeat(api, old, app_version="1.3.2")
    h = health(api, admin)
    n = h["New"]
    assert (n["app_version"], n["app_build"], n["android_version"], n["sdk_int"], n["manufacturer"], n["model"]) == \
        ("1.3.4", 8, "14", 34, "samsung", "SM-A156E")
    assert n["permissions"][:2] == [{"key": "call_log", "granted": True, "label": "Call log"},
                                    {"key": "contacts", "granted": True, "label": "Contacts"}]
    assert [p["key"] for p in n["permissions"]] == list(STATUS["permissions"])  # known keys: label-map order
    assert {p["key"]: p["label"] for p in n["permissions"]}["battery_unrestricted"] == "Battery: Unrestricted"
    assert n["missing_permissions"] == ["battery_unrestricted"]
    assert n["device_status_at"].endswith("+05:30")
    perm_issue = [i for i in n["issues"] if i["code"] == "permissions_missing"]
    assert [i["title"] for i in perm_issue] == ["Missing on the phone: Battery: Unrestricted"]

    o = h["Old"]
    assert (o["permissions"], o["missing_permissions"], o["device_status_at"], o["app_build"]) == (None, [], None, None)
    assert "permissions_missing" not in [i["code"] for i in o["issues"]]


def test_health_labels_unknown_permission_keys_with_the_key(api, admin, agent):
    heartbeat(api, agent, device_status={"permissions": {
        "zz_new": True, "exact_alarms": False, "cube_installed": False, "call_log": True}})
    [h] = health(api, admin).values()
    # Known keys first (label-map order), then unknown ones A-Z, whatever order JSONB keeps.
    assert h["permissions"] == [{"key": "call_log", "granted": True, "label": "Call log"},
                                {"key": "cube_installed", "granted": False, "label": "Cube ACR installed"},
                                {"key": "exact_alarms", "granted": False, "label": "exact_alarms"},
                                {"key": "zz_new", "granted": True, "label": "zz_new"}]
    assert h["missing_permissions"] == ["cube_installed", "exact_alarms"]
    [i] = [i for i in h["issues"] if i["code"] == "permissions_missing"]
    assert i["title"] == "Missing on the phone: Cube ACR installed, exact_alarms"


def test_health_falls_back_to_the_pairing_brand(api, admin, agent):
    db = SessionLocal()
    db.query(models.Device).filter_by(id=agent.device_id).update({"brand": "Redmi", "model": "23053RN02I"})
    db.commit()
    db.close()
    [h] = health(api, admin).values()
    assert (h["manufacturer"], h["model"]) == ("Redmi", "23053RN02I")
    heartbeat(api, agent, device_status={"manufacturer": "Xiaomi"})
    [h] = health(api, admin).values()
    assert h["manufacturer"] == "Xiaomi"


def test_health_uses_the_active_phone_only(api, admin, agent):
    heartbeat(api, agent, app_version="1.3.2")
    add_device(agent.id, permissions={"call_log": False}, deactivated_at=datetime.now(timezone.utc))
    [h] = health(api, admin).values()
    assert (h["permissions"], h["missing_permissions"]) == (None, [])


@pytest.mark.parametrize("perms", [None, {"call_log": False, "all_files_access": False, "battery_unrestricted": False}])
def test_device_status_never_affects_status(api, admin, agent, frozen_clock, perms):
    frozen_clock(IN_OFFICE)
    heartbeat(api, agent, **({} if perms is None else {"device_status": {"permissions": perms}}))
    [h] = health(api, admin).values()
    assert (h["status"], h["app_active"]) == ("online", True)
    frozen_clock(IN_OFFICE + timedelta(hours=2))
    [h] = health(api, admin).values()
    assert h["status"] == "offline"


# ---------- the issue ----------

OK = IssueInput(
    status="online", last_seen_at=IN_OFFICE - timedelta(minutes=5), agent_created_at=IN_OFFICE - timedelta(days=30),
    offline_count_today=0, offline_minutes_today=0, days=7,
    answered_calls=10, recordings=10, missing=0, phone_calls_any=12, too_large=0,
    whatsapp_calls_any=3, whatsapp_uploaded_any=2,
    recording_sources={"phone_calls": "dialer", "whatsapp_tracking": True, "whatsapp_recording": True,
                       "notification_access": True, "whatsapp_notifications_suspect": False},
    app_version="1.4.0", contacts_permission=True,
)


def test_missing_permissions_issue_labels_and_severity():
    [i] = build_issues(replace(OK, missing_permissions=["battery_unrestricted", "exact_alarms"]), IN_OFFICE)
    assert (i.code, i.severity, i.title) == \
        ("permissions_missing", "medium", "Missing on the phone: Battery: Unrestricted, exact_alarms")
    [i] = build_issues(replace(OK, missing_permissions=["call_log", "cube_installed"]), IN_OFFICE)
    assert (i.severity, i.title) == ("high", "Missing on the phone: Call log, Cube ACR installed")
    [i] = build_issues(replace(OK, missing_permissions=["all_files_access"]), IN_OFFICE)
    assert (i.severity, i.title) == ("high", "Missing on the phone: Files: All files access")
    assert "recordings" in i.detail
    [i] = build_issues(replace(OK, missing_permissions=["phone_state"]), IN_OFFICE)  # not critical any more
    assert (i.severity, i.title) == ("medium", "Missing on the phone: Phone state")
    for key in ("battery_unrestricted", "notification_listener", "cube_installed"):
        [i] = build_issues(replace(OK, missing_permissions=[key]), IN_OFFICE)
        assert i.severity == "medium", key
    assert build_issues(OK, IN_OFFICE) == []


def test_contacts_and_notification_access_are_not_reported_twice():
    issues = build_issues(replace(OK, contacts_permission=False, missing_permissions=["contacts"]), IN_OFFICE)
    assert [i.code for i in issues] == ["contacts_permission_missing"]
    no_access = replace(OK, recording_sources={**OK.recording_sources, "notification_access": False},
                        missing_permissions=["notification_listener"])
    assert [i.code for i in build_issues(no_access, IN_OFFICE)] == ["notification_access_off"]
    # Tracking on and no "Notification access is off" issue: the missing listener shows up.
    unreported = replace(OK, recording_sources={**OK.recording_sources, "notification_access": None},
                         missing_permissions=["notification_listener"])
    assert [i.title for i in build_issues(unreported, IN_OFFICE)] == ["Missing on the phone: Notification access"]


@pytest.mark.parametrize("tracking, counted", [(True, True), (False, False), (None, False)])
def test_notification_listener_counts_only_while_whatsapp_tracking_is_on(tracking, counted):
    perms = {"call_log": True, "notification_listener": False, "cube_installed": False}
    sources = {} if tracking is None else {"whatsapp_tracking": tracking}
    expected = ["notification_listener", "cube_installed"] if counted else ["cube_installed"]
    assert missing_permission_keys(perms, sources) == expected
    assert missing_permission_keys(perms, None) == ["cube_installed"]  # no recording_sources reported


def test_health_skips_notification_listener_without_whatsapp_tracking(api, admin, new_agent):
    on, off = new_agent(name="On"), new_agent(name="Off")
    perms = {"call_log": True, "all_files_access": True, "notification_listener": False}
    heartbeat(api, on, recording_sources={"whatsapp_tracking": True}, device_status={"permissions": perms})
    heartbeat(api, off, recording_sources={"whatsapp_tracking": False}, device_status={"permissions": perms})
    h = health(api, admin)
    assert h["On"]["missing_permissions"] == ["notification_listener"]
    assert h["Off"]["missing_permissions"] == []
    assert "permissions_missing" not in [i["code"] for i in h["Off"]["issues"]]
    # It is still listed (as not granted) so the panel can show it.
    assert {p["key"]: p["granted"] for p in h["Off"]["permissions"]}["notification_listener"] is False
