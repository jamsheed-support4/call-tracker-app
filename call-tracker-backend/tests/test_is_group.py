"""calls.is_group (app v1.3.3): accepted on WhatsApp calls in /calls/batch,
returned by /admin/calls and /integrations/calls, kept from the notification
call when a Cube call merges into it; and the cleanup script's
--drop-cube-call (manual Cube drops)."""
import logging
from datetime import datetime, timedelta, timezone

import pytest

from app import models
from app.core import config
from app.db.session import SessionLocal
from conftest import add_call, add_recording

T0 = datetime(2026, 11, 18, 6, 0, tzinfo=timezone.utc)
INTEGRATION_KEY = "test-integration-key-0123456789abcdef"


def at(seconds):
    return (T0 + timedelta(seconds=seconds)).isoformat()


def wa(key, source="notification", direction="incoming", duration=120, start=0, name="Team Chat", **kw):
    return {"channel": "whatsapp", "source": source, "client_key": key, "direction": direction,
            "duration_sec": duration, "started_at": at(start), "contact_name": name, **kw}


def batch(api, agent, calls):
    res = api.post("/calls/batch", headers=agent.headers, json={
        "device_id": agent.device_id, "user_id": agent.id, "calls": calls})
    assert res.status_code == 200, res.text
    return res.json()


def stored(user_id):
    db = SessionLocal()
    try:
        return {(c.client_key or c.client_call_id): c.is_group
                for c in db.query(models.Call).filter(models.Call.user_id == user_id)}
    finally:
        db.close()


def calls_by_id(user_id):
    db = SessionLocal()
    try:
        return {c.id: c for c in db.query(models.Call).filter(models.Call.user_id == user_id)}
    finally:
        db.close()


# ---------- /calls/batch ----------

def test_batch_stores_is_group_on_whatsapp_calls(api, agent):
    batch(api, agent, [wa("g", is_group=True), wa("s", is_group=False, start=600), wa("old", start=1200)])
    assert stored(agent.id) == {"g": True, "s": False, "old": None}  # missing = not reported


def test_is_group_is_ignored_on_phone_calls(api, agent):
    batch(api, agent, [{"client_call_id": "1", "channel": "phone", "direction": "outgoing",
                        "started_at": at(0), "duration_sec": 30, "phone_number": "+919800000001",
                        "is_group": True}])
    assert stored(agent.id) == {"1": None}


def test_invalid_is_group_is_ignored_not_a_422(api, agent, caplog):
    with caplog.at_level(logging.WARNING):
        batch(api, agent, [wa("a", is_group="yes"), wa("b", is_group=1, start=600)])
    assert stored(agent.id) == {"a": None, "b": None}
    assert "Ignoring invalid is_group" in caplog.text


def test_old_apk_payloads_without_the_new_fields_still_work(api, agent):
    # v1.1.x phone call: no channel at all.
    res = batch(api, agent, [{"client_call_id": "42", "direction": "incoming", "started_at": at(0),
                              "duration_sec": 30, "phone_number": "+919800000001"}])
    assert res["received"] == 1
    # v1.3.1 WhatsApp call: no is_group.
    batch(api, agent, [wa("w1", start=600)])
    assert stored(agent.id) == {"42": None, "w1": None}
    # Old heartbeat: no body, and a body without contacts_permission.
    assert api.post("/sync/heartbeat", headers=agent.headers).status_code == 200
    assert api.post("/sync/heartbeat", headers=agent.headers,
                    json={"app_version": "1.3.1"}).status_code == 200


# ---------- read APIs ----------

def test_admin_calls_returns_is_group(api, agent, admin):
    batch(api, agent, [wa("g", is_group=True, name="Group"), wa("s", is_group=False, start=600, name="Solo"),
                       wa("o", start=1200, name="Old")])
    items = api.get("/admin/calls", headers=admin.headers).json()["items"]
    assert {c["contact_name"]: c["is_group"] for c in items} == {"Group": True, "Solo": False, "Old": None}


def test_integrations_calls_returns_is_group(api, agent, monkeypatch):
    monkeypatch.setattr(config, "integration_settings",
                        config.IntegrationSettings(integration_api_key=INTEGRATION_KEY, _env_file=None))
    batch(api, agent, [wa("g", is_group=True, name="Group"), wa("o", start=600, name="Old")])
    add_call(agent, contact_name="Phone")
    body = api.get("/integrations/calls", headers={"X-API-Key": INTEGRATION_KEY}).json()
    assert {c["contact_name"]: c["is_group"] for c in body["items"]} == {"Group": True, "Old": None, "Phone": None}
    one = next(c for c in body["items"] if c["contact_name"] == "Group")
    detail = api.get(f"/integrations/calls/{one['id']}", headers={"X-API-Key": INTEGRATION_KEY}).json()
    assert detail["is_group"] is True


# ---------- merge keeps the notification's is_group ----------

@pytest.mark.parametrize("notif_group, cube_group", [(True, None), (False, True), (None, True)])
@pytest.mark.parametrize("cube_first", [False, True])
def test_merge_keeps_the_notifications_is_group(api, agent, notif_group, cube_group, cube_first):
    notif = wa("n1", is_group=notif_group)
    cube = wa("c1", source="cube", direction="unknown", duration=118, start=3, is_group=cube_group)
    for c in ([cube, notif] if cube_first else [notif, cube]):
        batch(api, agent, [c])
    assert stored(agent.id) == {"n1": notif_group}  # Cube row merged away


# ---------- scripts/merge_whatsapp_duplicates.py --drop-cube-call ----------

def test_drop_cube_call_dry_run_then_apply(agent, fake_storage, caplog):
    from scripts import merge_whatsapp_duplicates as script

    c1 = add_call(agent, channel="whatsapp", source="cube", client_key="c1", direction="unknown",
                  duration=40, status="uploaded", number=None, contact_name="Stray", started_at=T0)
    fake_storage.files[f"{c1}.m4a"] = (b"audio", "audio/mp4")
    add_recording(c1, f"{c1}.m4a")
    c2 = add_call(agent, channel="whatsapp", source="cube", client_key="c2", direction="unknown",
                  duration=0, status="not_needed", number=None, contact_name="Empty",
                  started_at=T0 + timedelta(hours=1))
    keep = add_call(agent, channel="whatsapp", source="cube", client_key="c3", direction="unknown",
                    duration=50, number=None, contact_name="Other", started_at=T0 + timedelta(hours=2))

    lines = []
    assert script.drop_calls([c1, c2, c1], apply=False, out=lines.append) == 2  # duplicates once
    text = "\n".join(lines)
    assert "WOULD DROP (by hand)" in text and c1 in text and c2 in text and "'Stray'" in text
    assert set(calls_by_id(agent.id)) == {c1, c2, keep}  # dry run: nothing changed

    with caplog.at_level(logging.WARNING, logger="app.services.whatsapp_merge"):
        assert script.drop_calls([c1, c2], apply=True, out=lines.append) == 2
    assert set(calls_by_id(agent.id)) == {keep}
    assert f"{c1}.m4a" not in fake_storage.files   # recording gone from storage
    db = SessionLocal()
    try:
        assert db.query(models.Recording).filter(models.Recording.call_id == c1).first() is None
    finally:
        db.close()
    assert caplog.text.count("WhatsApp Cube call dropped by hand") == 2


@pytest.mark.parametrize("kind", ["phone", "notification", "missing", "not_a_uuid"])
def test_drop_cube_call_refuses_anything_but_a_whatsapp_cube_call(agent, kind):
    from scripts import merge_whatsapp_duplicates as script
    from app.services.whatsapp_merge import NotACubeCall

    cube = add_call(agent, channel="whatsapp", source="cube", client_key="c1", direction="unknown",
                    duration=40, number=None, contact_name="Stray", started_at=T0)
    bad = {
        "phone": lambda: add_call(agent, contact_name="Phone"),
        "notification": lambda: add_call(agent, channel="whatsapp", source="notification", client_key="n1",
                                         direction="incoming", number=None, started_at=T0),
        "missing": lambda: "00000000-0000-0000-0000-000000000000",
        "not_a_uuid": lambda: "nope",
    }[kind]()
    before = set(calls_by_id(agent.id))
    with pytest.raises(NotACubeCall):
        script.drop_calls([cube, bad], apply=True, out=lambda *_: None)
    assert set(calls_by_id(agent.id)) == before  # refused: the valid Cube call isn't dropped either


def test_drop_cube_call_cli_needs_the_host_confirmed(agent, monkeypatch, capsys):
    from scripts import merge_whatsapp_duplicates as script

    cube = add_call(agent, channel="whatsapp", source="cube", client_key="c1", direction="unknown",
                    duration=40, number=None, contact_name="Stray", started_at=T0)
    monkeypatch.setattr("builtins.input", lambda *_: "wrong-host")
    monkeypatch.setattr("sys.argv", ["merge_whatsapp_duplicates.py", "--drop-cube-call", cube, "--apply"])
    with pytest.raises(SystemExit):
        script.main()
    assert cube in calls_by_id(agent.id)

    monkeypatch.setattr("sys.argv", ["merge_whatsapp_duplicates.py", "--drop-cube-call", cube, "--apply", "--yes"])
    script.main()
    assert cube not in calls_by_id(agent.id)
    assert "Dropped 1 Cube call(s) by hand." in capsys.readouterr().out

    phone = add_call(agent, contact_name="Phone")
    monkeypatch.setattr("sys.argv", ["merge_whatsapp_duplicates.py", "--drop-cube-call", phone, "--apply", "--yes"])
    with pytest.raises(SystemExit, match="Refused, nothing dropped"):
        script.main()
    assert phone in calls_by_id(agent.id)
