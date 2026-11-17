"""The 30-minute status check, end of office day, alerts, the internal job
endpoint and the scheduler's job list. Time is always frozen / passed in."""
from datetime import date, datetime, time, timedelta

import pytest

from app import models
from app.core.constants import IST
from app.db.session import SessionLocal
from app.scheduler import build_scheduler
from app.services import status_check_service as job
from conftest import add_device

MON, TUE, SAT, SUN = date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 21), date(2026, 11, 22)
NEXT_MON = date(2026, 11, 23)
TOKEN = {"X-Internal-Job-Token": "test-job-token"}


def at(day, h, m=0):
    return datetime.combine(day, time(h, m), IST)


@pytest.fixture
def db(clean_db):
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture
def make_agent(make_user):
    """An agent with an active device; seen=<datetime> sets last seen."""
    def make(name, seen=None, created=None, **kw):
        a = make_user(role="agent", name=name, **kw)
        a.device_id = add_device(a.id, last_synced_at=seen)
        if created is not None:
            set_user(a.id, created_at=created)
        return a
    return make


def set_user(user_id, **values):
    s = SessionLocal()
    s.query(models.User).filter(models.User.id == user_id).update(values)
    s.commit()
    s.close()


def seen(agent, when):
    s = SessionLocal()
    s.query(models.Device).filter(models.Device.id == agent.device_id).update(
        {models.Device.last_synced_at: when})
    s.commit()
    s.close()


def run(db, now):
    return job.run_status_check(db, now=now)


def rows(db, model, **filters):
    db.expire_all()
    q = db.query(model)
    for k, v in filters.items():
        q = q.filter(getattr(model, k) == v)
    return q.all()


def open_alerts(db, agent_id=None):
    db.expire_all()
    q = db.query(models.Alert).filter(models.Alert.resolved_at.is_(None))
    if agent_id:
        q = q.filter(models.Alert.agent_id == agent_id)
    return sorted(a.type for a in q.all())


# ---------- slots ----------

@pytest.mark.parametrize("day,slots", [(MON, 17), (SAT, 12), (SUN, 0)])
def test_one_row_per_agent_per_slot_over_a_day(db, make_agent, day, slots):
    a = make_agent("Asha")
    b = make_agent("Binu")
    for h in range(0, 24):
        for m in (0, 15, 30, 45):
            when = at(day, h, m)
            seen(a, when)  # Asha is always online
            run(db, when)
    checks = rows(db, models.AgentStatusCheck)
    assert len(checks) == 2 * slots
    assert len({(c.agent_id, c.slot_at) for c in checks}) == 2 * slots
    assert {c.status for c in checks if c.agent_id == a.id} <= {"online"}
    assert {c.status for c in checks if c.agent_id == b.id} <= {"never_synced"}


def test_run_records_the_current_slot(db, make_agent):
    a = make_agent("Asha", seen=at(MON, 10, 20))
    r = run(db, at(MON, 10, 29))
    assert (r.status, r.slot_at, r.checked, r.online) == ("ran", at(MON, 10, 15), 1, 1)
    [c] = rows(db, models.AgentStatusCheck)
    assert (c.agent_id, c.slot_at, c.status, c.last_seen_at) == (a.id, at(MON, 10, 15), "online", at(MON, 10, 20))


def test_running_twice_for_the_same_slot_is_a_noop(db, make_agent):
    make_agent("Asha", seen=at(MON, 9, 0))
    first = run(db, at(MON, 10, 15))
    second = run(db, at(MON, 10, 40))  # still the 10:15 slot
    assert (first.status, first.episodes_opened, first.alerts_created) == ("ran", 1, ["agent_offline"])
    assert (second.status, second.slot_at) == ("already_recorded", at(MON, 10, 15))
    assert len(rows(db, models.AgentStatusCheck)) == 1
    assert len(rows(db, models.AgentOfflineEpisode)) == 1
    assert len(rows(db, models.Alert)) == 1


def test_new_agent_is_added_to_an_already_recorded_slot(db, make_agent):
    make_agent("Asha", seen=at(MON, 10, 0))
    run(db, at(MON, 10, 15))
    make_agent("Binu", seen=at(MON, 10, 10))
    r = run(db, at(MON, 10, 20))
    assert (r.status, r.checked) == ("ran", 1)
    assert len(rows(db, models.AgentStatusCheck)) == 2


@pytest.mark.parametrize("when", [at(MON, 9, 44), at(MON, 18, 0), at(SAT, 15, 30), at(SUN, 11)])
def test_outside_office_hours_does_nothing(db, make_agent, when):
    make_agent("Asha", seen=when - timedelta(days=2), created=when - timedelta(days=5))
    make_agent("Binu", created=when - timedelta(days=5))  # never synced
    r = run(db, when)
    assert r.status == "outside_office_hours" and r.slot_at is None
    assert rows(db, models.AgentStatusCheck) == []
    assert rows(db, models.AgentOfflineEpisode) == [] and rows(db, models.Alert) == []


def test_disabled_agents_and_admins_are_not_checked(db, make_agent, make_user):
    make_agent("Dev", seen=at(MON, 9), is_active=False)
    make_user(role="admin")
    assert run(db, at(MON, 12)).checked == 0


def test_locked_run_does_nothing(db, make_agent):
    make_agent("Asha", seen=at(MON, 9))
    other = SessionLocal()
    try:
        from sqlalchemy import text
        assert other.execute(text("SELECT pg_try_advisory_xact_lock(:k)"),
                             {"k": job.STATUS_CHECK_LOCK}).scalar()
        r = run(db, at(MON, 12))
        assert r.status == "locked"
        assert rows(db, models.AgentStatusCheck) == []
    finally:
        other.rollback()
        other.close()
    assert run(db, at(MON, 12)).status == "ran"


# ---------- episodes ----------

def test_episode_opens_and_closes(db, make_agent):
    a = make_agent("Asha", seen=at(MON, 10, 0))
    run(db, at(MON, 10, 15))  # 15 min: online
    assert rows(db, models.AgentOfflineEpisode) == []
    r = run(db, at(MON, 10, 45))  # 45 min: offline
    assert (r.offline, r.episodes_opened) == (1, 1)
    [ep] = rows(db, models.AgentOfflineEpisode)
    assert (ep.started_at, ep.detected_at, ep.ended_at) == (at(MON, 10, 0), at(MON, 10, 45), None)
    run(db, at(MON, 11, 15))  # still offline: same episode
    assert len(rows(db, models.AgentOfflineEpisode)) == 1

    seen(a, at(MON, 11, 30))  # back (e.g. via the old-device fallback, without the sync path)
    r = run(db, at(MON, 11, 45))
    assert r.episodes_closed == 1
    [ep] = rows(db, models.AgentOfflineEpisode)
    assert (ep.ended_at, ep.duration_minutes) == (at(MON, 11, 30), 90)
    assert open_alerts(db) == []


def test_heartbeat_closes_open_episode_between_checks(api, agent, frozen_clock):
    db = SessionLocal()
    try:
        seen(agent, at(MON, 10, 0))
        run(db, at(MON, 10, 45))
        frozen_clock(at(MON, 11, 5))
        assert api.post("/sync/heartbeat", headers=agent.headers).status_code == 200
        [ep] = rows(db, models.AgentOfflineEpisode)
        assert (ep.ended_at, ep.duration_minutes) == (at(MON, 11, 5), 65)
        assert open_alerts(db) == []
        r = run(db, at(MON, 11, 15))  # the next check sees it online, nothing to close
        assert (r.online, r.episodes_closed) == (1, 0)
    finally:
        db.close()


@pytest.mark.parametrize("day,last_slot,day_end", [
    (MON, (17, 45), (18, 0)),
    (SAT, (15, 15), (15, 30)),
])
def test_end_of_day_closes_open_episodes(db, make_agent, day, last_slot, day_end):
    make_agent("Asha", seen=at(day, 14, 0))
    run(db, at(day, *last_slot))
    assert len(open_alerts(db)) >= 1
    r = job.run_end_of_day(db, now=at(day, *day_end))
    assert (r.status, r.episodes_closed) == ("ran", 1)
    [ep] = rows(db, models.AgentOfflineEpisode)
    assert ep.ended_at == at(day, *day_end)
    start = at(day, 14, 0)
    assert ep.duration_minutes == (at(day, *day_end) - start).seconds // 60
    assert open_alerts(db) == []  # agent_offline, agent_offline_long resolved at day end


def test_end_of_day_before_the_end_closes_nothing(db, make_agent):
    make_agent("Asha", seen=at(MON, 14, 0))
    run(db, at(MON, 17, 45))
    assert job.run_end_of_day(db, now=at(MON, 17, 59)).episodes_closed == 0


def test_episode_reopens_next_office_day_and_counts_only_office_minutes(db, make_agent):
    # Away from Saturday 14:40: Saturday's episode ends at 15:30; Monday's check
    # reopens it, counting from 09:45 (never the night or Sunday).
    make_agent("Asha", seen=at(SAT, 14, 40))
    assert run(db, at(SAT, 15, 15)).episodes_opened == 1  # 35 min
    job.run_end_of_day(db, now=at(SAT, 15, 30))
    [sat] = rows(db, models.AgentOfflineEpisode)
    assert (sat.ended_at, sat.duration_minutes) == (at(SAT, 15, 30), 50)

    assert run(db, at(SUN, 11, 0)).status == "outside_office_hours"
    assert run(db, at(NEXT_MON, 9, 45)).episodes_opened == 1
    run(db, at(NEXT_MON, 10, 45))
    job.run_end_of_day(db, now=at(NEXT_MON, 18, 0))
    mon = [e for e in rows(db, models.AgentOfflineEpisode) if e.id != sat.id]
    assert [(e.started_at, e.ended_at, e.duration_minutes) for e in mon] == [
        (at(SAT, 14, 40), at(NEXT_MON, 18, 0), 495)]  # 09:45-18:00 only


def test_missed_end_of_day_is_caught_up_by_the_next_check(db, make_agent):
    make_agent("Asha", seen=at(MON, 16, 0))
    run(db, at(MON, 17, 15))
    # No 18:00 run (restart). Tuesday's first check closes Monday's episode at 18:00.
    run(db, at(TUE, 9, 45))
    eps = sorted(rows(db, models.AgentOfflineEpisode), key=lambda e: e.detected_at)
    assert [(e.ended_at, e.duration_minutes) for e in eps] == [(at(MON, 18, 0), 120), (None, None)]


def test_end_of_day_retention_deletes_old_checks(db, make_agent):
    a = make_agent("Asha", seen=at(MON, 12))
    now = at(MON, 18)
    for days, keep in ((91, False), (89, True)):
        db.add(models.AgentStatusCheck(agent_id=a.id, slot_at=now - timedelta(days=days),
                                       status="online", created_at=now))
    db.commit()
    assert job.run_end_of_day(db, now=now).checks_deleted == 1
    assert [c.slot_at for c in rows(db, models.AgentStatusCheck)] == [now - timedelta(days=89)]


# ---------- alerts ----------

def test_offline_alert_created_once_per_episode(db, make_agent):
    a = make_agent("Asha", seen=at(MON, 10, 0))
    assert run(db, at(MON, 10, 45)).alerts_created == ["agent_offline"]
    for h, m in ((11, 15), (11, 45)):
        assert run(db, at(MON, h, m)).alerts_created == []
    [alert] = rows(db, models.Alert)
    assert (alert.type, alert.severity, alert.agent_id, alert.title) == (
        "agent_offline", "medium", a.id, "Asha is offline")
    assert alert.detail == "Last seen today, 10:00 AM."
    assert alert.episode_id == rows(db, models.AgentOfflineEpisode)[0].id


def test_offline_alert_escalates_after_two_hours(db, make_agent):
    make_agent("Asha", seen=at(MON, 10, 0))
    run(db, at(MON, 10, 45))
    assert run(db, at(MON, 11, 45)).alerts_created == []  # 1 h 45 min
    assert run(db, at(MON, 12, 15)).alerts_created == ["agent_offline_long"]  # 2 h 15 min
    assert run(db, at(MON, 12, 45)).alerts_created == []
    long = [x for x in rows(db, models.Alert) if x.type == "agent_offline_long"]
    assert [(x.severity, x.title) for x in long] == [("high", "Asha offline for 2 h 15 min")]


def test_long_offline_threshold_override(db, make_agent, office_settings):
    office_settings(alert_long_offline_minutes=60)
    make_agent("Asha", seen=at(MON, 10, 0))
    run(db, at(MON, 10, 45))
    assert run(db, at(MON, 11, 15)).alerts_created == ["agent_offline_long"]


def test_long_alert_counts_office_minutes_only(db, make_agent):
    make_agent("Asha", seen=at(MON - timedelta(days=3), 15, 0))  # Friday 15:00
    r = run(db, at(MON, 9, 45))
    assert r.alerts_created == ["agent_offline"]  # 0 office minutes today so far
    assert run(db, at(MON, 11, 45)).alerts_created == ["agent_offline_long"]  # 09:45 + 2 h


def bounce(db, agent, offs):
    """For each (h, m): a check finds the agent offline, then the phone comes
    back 30 min later and that check sees it online. Returns alerts created."""
    created = []
    for h, m in offs:
        created += run(db, at(MON, h, m)).alerts_created
        back = at(MON, h, m) + timedelta(minutes=30)
        seen(agent, back)
        run(db, back)
    return created


def test_frequent_offline_on_the_third_episode_and_resolved_at_day_end(db, make_agent):
    a = make_agent("Asha", seen=at(MON, 9, 0))
    created = bounce(db, a, [(9, 45), (10, 45), (11, 45)])
    assert created == ["agent_offline", "agent_offline", "agent_offline", "frequent_offline"]
    assert len(rows(db, models.AgentOfflineEpisode)) == 3
    assert open_alerts(db, a.id) == ["frequent_offline"]  # the offline ones closed with their episodes
    [fo] = [x for x in rows(db, models.Alert) if x.type == "frequent_offline"]
    assert (fo.title, fo.severity) == ("Asha went offline 3 times today", "medium")
    # A 4th episode doesn't duplicate it.
    assert "frequent_offline" not in bounce(db, a, [(13, 15)])

    job.run_end_of_day(db, now=at(MON, 18, 0))
    assert open_alerts(db) == []
    db.expire_all()
    assert db.get(models.Alert, fo.id).resolved_at == at(MON, 18, 0)


def test_frequent_offline_count_override(db, make_agent, office_settings):
    office_settings(alert_frequent_offline_count=2)
    a = make_agent("Asha", seen=at(MON, 9, 0))
    assert bounce(db, a, [(9, 45), (10, 45)])[-1] == "frequent_offline"


def test_never_synced_alert_after_24h_and_resolved_on_first_sync(api, make_user, frozen_clock):
    db = SessionLocal()
    try:
        a = make_user(role="agent", name="Asha")
        set_user(a.id, created_at=at(MON, 12) - timedelta(hours=23))
        assert run(db, at(MON, 12)).alerts_created == []  # 23 h: not yet
        set_user(a.id, created_at=at(MON, 12) - timedelta(hours=25))
        assert run(db, at(MON, 12, 30)).alerts_created == ["never_synced"]
        assert run(db, at(MON, 13, 0)).alerts_created == []  # no duplicate
        [alert] = rows(db, models.Alert)
        assert (alert.severity, alert.title) == ("high", "Asha has never synced")

        # First sync: pair the phone and send a heartbeat.
        frozen_clock(at(MON, 13, 10))
        res = api.post("/devices/connect", json={"connect_code": a.connect_code})
        token = res.json()["access_token"]
        api.post("/sync/heartbeat", headers={"Authorization": f"Bearer {token}"})
        assert open_alerts(db) == []
        db.expire_all()
        assert db.get(models.Alert, alert.id).resolved_at == at(MON, 13, 10)
    finally:
        db.close()


def test_no_alerts_outside_office_hours(db, make_agent):
    from app.services import alert_service
    a = make_agent("Asha", seen=at(MON, 9))
    for when in (at(MON, 9, 44), at(MON, 18, 0), at(SUN, 12)):
        assert alert_service.create_alert(db, agent_id=a.id, type="agent_offline", severity="medium",
                                          title="x", at=when) is None
    assert rows(db, models.Alert) == []


def test_no_duplicate_open_alert_of_the_same_type(db, make_agent):
    from app.services import alert_service
    a = make_agent("Asha", seen=at(MON, 9))
    kw = dict(agent_id=a.id, type="agent_offline", severity="medium", title="x")
    assert alert_service.create_alert(db, at=at(MON, 10), **kw) is not None
    assert alert_service.create_alert(db, at=at(MON, 11), **kw) is None
    alert_service.resolve_alerts(db, a.id, ["agent_offline"], at(MON, 11))
    assert alert_service.create_alert(db, at=at(MON, 12), **kw) is not None  # a new one after resolving
    db.commit()
    assert len(rows(db, models.Alert)) == 2


def test_notify_is_called_once_per_new_alert(db, make_agent, monkeypatch):
    from app.services import alert_service
    sent = []
    monkeypatch.setattr(alert_service, "notify", lambda alert: sent.append(alert.type))
    make_agent("Asha", seen=at(MON, 9, 0))
    run(db, at(MON, 9, 45))
    run(db, at(MON, 10, 15))
    assert sent == ["agent_offline"]


# ---------- POST /internal/jobs/status-check ----------

def test_job_endpoint_requires_the_token(api, admin):
    assert api.post("/internal/jobs/status-check").status_code == 401
    assert api.post("/internal/jobs/status-check", headers={"X-Internal-Job-Token": "nope"}).status_code == 401
    assert api.post("/internal/jobs/status-check", headers=admin.headers).status_code == 401


def test_job_endpoint_off_without_token(api, office_settings):
    office_settings(internal_job_token=None)
    assert api.post("/internal/jobs/status-check", headers=TOKEN).status_code == 503


def test_job_endpoint_runs_then_is_a_noop(api, make_agent, frozen_clock):
    make_agent("Asha", seen=at(MON, 9, 0))
    frozen_clock(at(MON, 10, 16))
    res = api.post("/internal/jobs/status-check", headers=TOKEN)
    assert res.status_code == 200
    body = res.json()
    assert (body["status"], body["checked"], body["offline"], body["alerts_created"]) == (
        "ran", 1, 1, ["agent_offline"])
    assert datetime.fromisoformat(body["slot_at"]) == at(MON, 10, 15)
    res = api.post("/internal/jobs/status-check", headers=TOKEN)
    assert (res.status_code, res.json()["status"]) == (200, "already_recorded")


@pytest.mark.parametrize("when", [at(MON, 7, 0), at(MON, 18, 0), at(SUN, 12)])
def test_job_endpoint_outside_office_hours_is_200_and_does_nothing(api, make_agent, frozen_clock, when):
    make_agent("Asha", seen=when - timedelta(days=1))
    frozen_clock(when)
    res = api.post("/internal/jobs/status-check", headers=TOKEN)
    assert (res.status_code, res.json()["status"], res.json()["slot_at"]) == (200, "outside_office_hours", None)
    db = SessionLocal()
    try:
        assert db.query(models.AgentStatusCheck).count() == 0
    finally:
        db.close()


# ---------- scheduler ----------

def test_scheduler_jobs_come_from_check_slots():
    jobs = {j.id: j for j in build_scheduler(today=MON).get_jobs()}
    checks = [i for i in jobs if i.startswith("status-check-")]
    assert len(checks) == 5 * 17 + 12
    assert not any(i.startswith("status-check-sun") for i in checks)
    assert {"status-check-mon-0945", "status-check-mon-1745", "status-check-sat-1515"} <= set(checks)
    assert "status-check-mon-1815" not in checks and "status-check-sat-1545" not in checks
    assert sorted(i for i in jobs if i.startswith("end-of-day-")) == [
        f"end-of-day-{d}" for d in ("fri", "mon", "sat", "thu", "tue", "wed")]
    trigger = str(jobs["end-of-day-sat"].trigger)
    assert "hour='15'" in trigger and "minute='30'" in trigger


def test_scheduler_follows_settings(office_settings):
    office_settings(office_hours=(
        '{"mon":"09:00-10:00","tue":null,"wed":null,"thu":null,"fri":null,"sat":null,"sun":"10:00-11:00"}'))
    ids = sorted(j.id for j in build_scheduler(today=MON).get_jobs())
    assert ids == ["end-of-day-mon", "end-of-day-sun", "status-check-mon-0900", "status-check-mon-0930",
                   "status-check-sun-1000", "status-check-sun-1030"]


def test_scheduler_off_when_disabled(office_settings):
    from app import scheduler
    office_settings(status_check_enabled=False)
    assert scheduler.start() is None


# ---------- the job endpoint's end-of-day close (cron without the scheduler) ----------

def post_job(api):
    res = api.post("/internal/jobs/status-check", headers=TOKEN)
    assert res.status_code == 200, res.text
    return res.json()


@pytest.mark.parametrize("day,last_slot,day_end", [
    (MON, (17, 45), (18, 0)),
    (SAT, (15, 15), (15, 30)),
])
def test_job_endpoint_closes_the_office_day_once(api, make_agent, frozen_clock, day, last_slot, day_end):
    make_agent("Asha", seen=at(day, 14, 0))
    frozen_clock(at(day, *last_slot))
    assert post_job(api)["episodes_opened"] == 1

    frozen_clock(at(day, *day_end))
    body = post_job(api)
    assert (body["status"], body["episodes_closed"], body["slot_at"]) == ("end_of_day_closed", 1, None)
    db = SessionLocal()
    try:
        [ep] = db.query(models.AgentOfflineEpisode).all()
        assert ep.ended_at == at(day, *day_end)
        assert db.query(models.Alert).filter(models.Alert.resolved_at.is_(None)).count() == 0
        assert {a.resolved_at for a in db.query(models.Alert).all()} == {at(day, *day_end)}
    finally:
        db.close()

    # Idempotent: a second call (or a later one that evening) does nothing.
    assert post_job(api)["status"] == "outside_office_hours"
    frozen_clock(at(day, 22, 0))
    assert post_job(api)["status"] == "outside_office_hours"


def test_job_endpoint_after_in_process_end_of_day_does_nothing(api, db, make_agent, frozen_clock):
    make_agent("Asha", seen=at(MON, 14, 0))
    run(db, at(MON, 17, 45))
    job.run_end_of_day(db, now=at(MON, 18, 0))  # the scheduler got there first
    frozen_clock(at(MON, 18, 0))
    assert post_job(api)["status"] == "outside_office_hours"


def test_job_endpoint_closes_a_missed_day_later_off_hours(api, make_agent, frozen_clock):
    # Saturday's close never ran; a call on Sunday still catches it up, at 15:30.
    make_agent("Asha", seen=at(SAT, 14, 0))
    frozen_clock(at(SAT, 15, 15))
    post_job(api)
    frozen_clock(at(SUN, 11, 0))
    assert post_job(api)["status"] == "end_of_day_closed"
    db = SessionLocal()
    try:
        assert db.query(models.AgentOfflineEpisode).one().ended_at == at(SAT, 15, 30)
    finally:
        db.close()


def test_job_endpoint_resolves_frequent_offline_at_day_end(api, db, make_agent, frozen_clock):
    a = make_agent("Asha", seen=at(MON, 9, 0))
    bounce(db, a, [(9, 45), (10, 45), (11, 45)])  # 3 episodes, all closed again
    assert open_alerts(db) == ["frequent_offline"]
    frozen_clock(at(MON, 18, 0))
    body = post_job(api)
    assert (body["status"], body["episodes_closed"]) == ("end_of_day_closed", 0)
    assert open_alerts(db) == []


def test_job_endpoint_before_the_day_ends_keeps_episodes_open(api, make_agent, frozen_clock):
    # 07:00 Monday: nothing from a finished office day is open.
    make_agent("Asha", seen=at(MON, 6, 0))
    frozen_clock(at(MON, 7, 0))
    assert post_job(api)["status"] == "outside_office_hours"


def test_job_endpoint_end_of_day_runs_retention(api, db, make_agent, frozen_clock):
    a = make_agent("Asha", seen=at(MON, 14, 0))
    run(db, at(MON, 17, 45))
    db.add(models.AgentStatusCheck(agent_id=a.id, slot_at=at(MON, 18) - timedelta(days=91),
                                   status="online", created_at=at(MON, 18)))
    db.commit()
    frozen_clock(at(MON, 18, 0))
    assert post_job(api)["checks_deleted"] == 1


def test_job_endpoint_end_of_day_locked(api, make_agent, frozen_clock):
    from sqlalchemy import text
    make_agent("Asha", seen=at(MON, 14, 0))
    frozen_clock(at(MON, 17, 45))
    post_job(api)
    frozen_clock(at(MON, 18, 0))
    other = SessionLocal()
    try:
        assert other.execute(text("SELECT pg_try_advisory_xact_lock(:k)"),
                             {"k": job.END_OF_DAY_LOCK}).scalar()
        assert post_job(api)["status"] == "locked"
    finally:
        other.rollback()
        other.close()
    assert post_job(api)["status"] == "end_of_day_closed"
