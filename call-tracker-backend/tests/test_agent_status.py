"""Agent status rules, "last seen" from every sync endpoint (24/7), the sync
path closing offline episodes, and app_version on the heartbeat."""
from datetime import date, datetime, time, timedelta

import pytest

from app import models
from app.core.constants import IST
from app.db.session import SessionLocal
from app.services import agent_status_service as svc
from conftest import add_call

MON, SAT, SUN = date(2026, 11, 16), date(2026, 11, 21), date(2026, 11, 22)


def at(day, h, m=0):
    return datetime.combine(day, time(h, m), IST)


# ---------- the rules ----------

@pytest.mark.parametrize("age,status,since", [
    (timedelta(minutes=0), "online", False),
    (timedelta(minutes=29, seconds=59), "online", False),
    (timedelta(minutes=29), "online", False),
    (timedelta(minutes=30), "offline", True),  # exactly 30 min = Offline
    (timedelta(days=4), "offline", True),
])
def test_status_in_office_hours(age, status, since):
    now = at(MON, 12)
    s = svc.agent_status(now - age, now)
    assert s.status == status
    assert s.offline_since == (now - age if since else None)
    assert s.app_active is (status == "online")


@pytest.mark.parametrize("now", [at(MON, 9, 44), at(MON, 18, 0), at(SAT, 15, 30), at(SUN, 12)])
def test_off_hours_with_app_active(now):
    s = svc.agent_status(now - timedelta(minutes=5), now)
    assert (s.status, s.offline_since, s.app_active) == ("off_hours", None, True)


def test_off_hours_app_not_active():
    now = at(SUN, 12)
    s = svc.agent_status(now - timedelta(hours=2), now)
    assert (s.status, s.offline_since, s.app_active) == ("off_hours", None, False)
    assert svc.agent_status(now - timedelta(minutes=30), now).app_active is False


@pytest.mark.parametrize("now", [at(MON, 12), at(SUN, 12)])
def test_never_synced_at_any_hour(now):
    s = svc.agent_status(None, now)
    assert (s.status, s.offline_since, s.app_active) == ("never_synced", None, False)


def test_offline_after_minutes_override(office_settings):
    office_settings(offline_after_minutes=15)
    now = at(MON, 12)
    assert svc.agent_status(now - timedelta(minutes=14), now).status == "online"
    assert svc.agent_status(now - timedelta(minutes=15), now).status == "offline"


def test_saturday_hours_override(office_settings):
    office_settings(office_hours=(
        '{"mon":"09:45-18:00","tue":"09:45-18:00","wed":"09:45-18:00","thu":"09:45-18:00",'
        '"fri":"09:45-18:00","sat":"10:00-14:00","sun":null}'))
    seen = at(SAT, 9, 0)
    assert svc.agent_status(seen, at(SAT, 9, 50)).status == "off_hours"
    assert svc.agent_status(seen, at(SAT, 10, 0)).status == "offline"
    assert svc.agent_status(at(SAT, 14, 0), at(SAT, 14, 10)).status == "off_hours"


# ---------- sync endpoints stay open 24/7 and update last seen ----------

def last_seen(device_id):
    db = SessionLocal()
    try:
        return db.get(models.Device, device_id).last_synced_at
    finally:
        db.close()


OFF_HOURS = [at(SUN, 3, 0), at(SUN, 14, 0), at(MON, 23, 30), at(SAT, 16, 0)]


@pytest.mark.parametrize("when", OFF_HOURS)
def test_heartbeat_off_hours_updates_last_seen(api, agent, frozen_clock, when):
    frozen_clock(when)
    res = api.post("/sync/heartbeat", headers=agent.headers)
    assert res.status_code == 200 and res.json()["status"] == "ok"
    assert last_seen(agent.device_id) == when


@pytest.mark.parametrize("when", OFF_HOURS)
def test_batch_off_hours_is_accepted_and_updates_last_seen(api, agent, frozen_clock, when):
    frozen_clock(when)
    res = api.post("/calls/batch", headers=agent.headers, json={
        "device_id": agent.device_id, "user_id": agent.id,
        "calls": [{"client_call_id": "1", "phone_number": "+919800000001", "direction": "outgoing",
                   "started_at": (when - timedelta(minutes=10)).isoformat(), "duration_sec": 60}],
    })
    assert res.status_code == 200, res.text
    assert res.json()["received"] == 1
    assert last_seen(agent.device_id) == when


@pytest.mark.parametrize("when", OFF_HOURS)
def test_upload_off_hours_is_accepted_and_updates_last_seen(api, agent, frozen_clock, when):
    add_call(agent, client_call_id="77", started_at=when - timedelta(hours=1))
    frozen_clock(when)
    res = api.post("/recordings/upload", headers=agent.headers,
                   data={"device_id": agent.device_id, "client_call_id": "77"},
                   files={"file": ("rec.m4a", b"audio", "audio/mp4")})
    assert res.status_code == 200, res.text
    assert last_seen(agent.device_id) == when


def test_too_large_upload_still_updates_last_seen(api, agent, frozen_clock, monkeypatch):
    from app.core import config
    monkeypatch.setattr(config.upload_settings, "max_upload_bytes", 3)
    add_call(agent, client_call_id="78")
    when = frozen_clock(at(SUN, 11))
    res = api.post("/recordings/upload", headers=agent.headers,
                   data={"device_id": agent.device_id, "client_call_id": "78"},
                   files={"file": ("rec.m4a", b"audio", "audio/mp4")})
    assert res.status_code == 413
    assert last_seen(agent.device_id) == when


def test_failed_batch_does_not_update_last_seen(api, agent, frozen_clock):
    frozen_clock(at(MON, 12))
    res = api.post("/calls/batch", headers=agent.headers,
                   json={"device_id": "00000000-0000-0000-0000-000000000000",
                         "user_id": agent.id, "calls": []})
    assert res.status_code in (403, 404)
    assert last_seen(agent.device_id) is None


# ---------- the sync path closes an open offline episode ----------

def open_episode(agent_id, started_at, detected_at):
    db = SessionLocal()
    try:
        ep = models.AgentOfflineEpisode(agent_id=agent_id, started_at=started_at, detected_at=detected_at)
        db.add(ep)
        db.flush()
        alert = models.Alert(agent_id=agent_id, type="agent_offline", severity="medium",
                             title="x", episode_id=ep.id, created_at=detected_at)
        db.add(alert)
        db.commit()
        return ep.id, alert.id
    finally:
        db.close()


def fresh(model, id_):
    db = SessionLocal()
    try:
        return db.get(model, id_)
    finally:
        db.close()


@pytest.mark.parametrize("endpoint", ["heartbeat", "batch"])
def test_contact_closes_open_episode(api, agent, frozen_clock, endpoint):
    ep_id, alert_id = open_episode(agent.id, at(MON, 10, 0), at(MON, 10, 45))
    frozen_clock(at(MON, 11, 20))
    if endpoint == "heartbeat":
        assert api.post("/sync/heartbeat", headers=agent.headers).status_code == 200
    else:
        assert api.post("/calls/batch", headers=agent.headers,
                        json={"device_id": agent.device_id, "user_id": agent.id,
                              "calls": []}).status_code == 200
    ep = fresh(models.AgentOfflineEpisode, ep_id)
    assert (ep.ended_at, ep.duration_minutes) == (at(MON, 11, 20), 80)
    assert fresh(models.Alert, alert_id).resolved_at == at(MON, 11, 20)


def test_contact_without_episode_changes_nothing_else(api, agent, frozen_clock):
    frozen_clock(at(MON, 11, 20))
    assert api.post("/sync/heartbeat", headers=agent.headers).status_code == 200
    db = SessionLocal()
    try:
        assert db.query(models.AgentOfflineEpisode).count() == 0
    finally:
        db.close()


def test_contact_resolves_never_synced(api, agent, frozen_clock):
    db = SessionLocal()
    db.add(models.Alert(agent_id=agent.id, type="never_synced", severity="high", title="x",
                        created_at=at(MON, 10)))
    db.commit()
    db.close()
    frozen_clock(at(MON, 11))
    api.post("/sync/heartbeat", headers=agent.headers)
    db = SessionLocal()
    try:
        assert db.query(models.Alert).one().resolved_at == at(MON, 11)
    finally:
        db.close()


def test_late_contact_never_ends_episode_past_its_office_day(api, agent, frozen_clock):
    # The end-of-day run was missed; the phone returns the next morning.
    ep_id, _ = open_episode(agent.id, at(MON, 17, 0), at(MON, 17, 45))
    frozen_clock(at(MON + timedelta(days=1), 8, 0))
    api.post("/sync/heartbeat", headers=agent.headers)
    ep = fresh(models.AgentOfflineEpisode, ep_id)
    assert (ep.ended_at, ep.duration_minutes) == (at(MON, 18, 0), 60)


# ---------- app_version on the heartbeat ----------

def device(device_id):
    return fresh(models.Device, device_id)


def test_heartbeat_stores_app_version_and_keeps_it(api, agent):
    assert api.post("/sync/heartbeat", headers=agent.headers, json={"app_version": " 1.4.0 "}).status_code == 200
    assert device(agent.device_id).app_version == "1.4.0"
    api.post("/sync/heartbeat", headers=agent.headers)  # old apps: no body
    api.post("/sync/heartbeat", headers=agent.headers, json={"recording_sources": {"phone_calls": "cube"}})
    assert device(agent.device_id).app_version == "1.4.0"


@pytest.mark.parametrize("bad", [123, "", "   ", "x" * 33, ["1.4"]])
def test_heartbeat_ignores_invalid_app_version(api, agent, bad):
    api.post("/sync/heartbeat", headers=agent.headers, json={"app_version": "1.3.1"})
    res = api.post("/sync/heartbeat", headers=agent.headers, json={"app_version": bad})
    assert res.status_code == 200 and res.json()["status"] == "ok"
    assert device(agent.device_id).app_version == "1.3.1"
