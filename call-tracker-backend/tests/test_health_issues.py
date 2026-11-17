"""Per-agent issues (health_issues.build_issues) and the new /admin/health
numbers: offline counts/minutes, online rate, calls after hours, checks today."""
from dataclasses import replace
from datetime import date, datetime, time, timedelta

import pytest

from app import models
from app.core.constants import IST
from app.db.session import SessionLocal
from app.services import health_service
from app.services import status_check_service as job
from app.services.health_issues import IssueInput, build_issues, format_duration, format_seen
from conftest import add_call, add_device

MON, SAT, SUN = date(2026, 11, 16), date(2026, 11, 21), date(2026, 11, 22)


def at(day, h, m=0):
    return datetime.combine(day, time(h, m), IST)


NOW = at(MON, 12, 0)

# A healthy, online agent: no issues.
OK = IssueInput(
    status="online", last_seen_at=NOW - timedelta(minutes=5), agent_created_at=NOW - timedelta(days=30),
    offline_count_today=0, offline_minutes_today=0, days=7,
    answered_calls=10, recordings=10, missing=0, phone_calls_any=12, too_large=0,
    whatsapp_calls_any=3, whatsapp_uploaded_any=2,
    recording_sources={"phone_calls": "dialer", "whatsapp_tracking": True, "whatsapp_recording": True,
                       "notification_access": True, "whatsapp_notifications_suspect": False},
    app_version="1.4.0",
)


def codes(i, **settings_kw):
    return [x.code for x in build_issues(i, NOW)]


def test_healthy_agent_has_no_issues():
    assert build_issues(OK, NOW) == []


def test_offline_issue():
    [i] = build_issues(replace(OK, status="offline", last_seen_at=NOW - timedelta(minutes=45)), NOW)
    assert (i.code, i.severity, i.title, i.detail) == (
        "offline", "high", "Offline for 45 min", "Last seen today, 11:15 AM")
    assert "tap Sync" in i.fix
    [i] = build_issues(replace(OK, status="offline", last_seen_at=at(date(2026, 11, 12), 14, 10)), NOW)
    assert (i.title, i.detail) == ("Offline for 3 days", "Last seen Thu 12 Nov, 2:10 PM")


@pytest.mark.parametrize("status", ["online", "off_hours"])
def test_no_offline_issue_unless_offline(status):
    assert "offline" not in codes(replace(OK, status=status, last_seen_at=NOW - timedelta(days=3)))


def test_frequent_offline():
    assert "frequent_offline" not in codes(replace(OK, offline_count_today=2))
    [i] = build_issues(replace(OK, offline_count_today=4, offline_minutes_today=95), NOW)
    assert (i.code, i.severity, i.title, i.detail) == (
        "frequent_offline", "medium", "Went offline 4 times today", "1 h 35 min offline in office hours today.")


def test_frequent_offline_threshold_from_settings(office_settings):
    office_settings(alert_frequent_offline_count=5)
    assert "frequent_offline" not in codes(replace(OK, offline_count_today=4))


def test_never_synced_replaces_everything_else():
    i = replace(OK, status="never_synced", last_seen_at=None, phone_calls_any=0, recording_sources=None,
                agent_created_at=at(date(2026, 11, 10), 10, 0))
    [x] = build_issues(i, NOW)
    assert (x.code, x.severity, x.title) == ("never_synced", "high", "Never synced since onboarding")
    assert x.detail.startswith("Added Tue 10 Nov, 10:00 AM")


@pytest.mark.parametrize("answered,recordings,severity", [
    (34, 26, "medium"), (10, 0, "high"), (10, 9, "low"),
])
def test_recording_gaps(answered, recordings, severity):
    [i] = build_issues(replace(OK, answered_calls=answered, recordings=recordings,
                               missing=answered - recordings), NOW)
    assert (i.code, i.severity) == ("recording_gaps", severity)
    assert i.title == f"{answered - recordings} of {answered} calls {'has' if answered - recordings == 1 else 'have'} no recording"


def test_no_recording_gaps_without_missing():
    assert "recording_gaps" not in codes(replace(OK, answered_calls=0, recordings=0, missing=0))


def test_recording_upload_failed():
    [i] = build_issues(replace(OK, too_large=3), NOW)
    assert (i.code, i.title) == ("recording_upload_failed", "3 recordings failed to upload")
    assert build_issues(replace(OK, too_large=1), NOW)[0].title == "1 recording failed to upload"


def test_no_calls():
    [i] = build_issues(replace(OK, phone_calls_any=0, answered_calls=0, recordings=0), NOW)
    assert (i.code, i.title) == ("no_calls", "No calls in the last 7 days")
    assert "no_calls" not in codes(replace(OK, phone_calls_any=1))


def test_notification_access_off():
    src = {**OK.recording_sources, "notification_access": False}
    [i] = build_issues(replace(OK, recording_sources=src, whatsapp_calls_any=0), NOW)
    assert (i.code, i.severity, i.title) == (
        "notification_access_off", "high", "Notification access is off — WhatsApp calls aren't tracked")
    # With WhatsApp tracking off it doesn't matter.
    off = {**src, "whatsapp_tracking": False, "whatsapp_recording": False}
    assert build_issues(replace(OK, recording_sources=off), NOW) == []


def test_no_whatsapp_calls_only_with_notification_access_on():
    assert codes(replace(OK, whatsapp_calls_any=0)) == ["no_whatsapp_calls"]
    i = build_issues(replace(OK, whatsapp_calls_any=0), NOW)[0]
    assert (i.severity, i.title) == ("low", "No WhatsApp call in 7 days")
    unknown = {**OK.recording_sources}
    del unknown["notification_access"]
    assert "no_whatsapp_calls" not in codes(replace(OK, whatsapp_calls_any=0, recording_sources=unknown))


def test_whatsapp_notifications_suspect():
    src = {**OK.recording_sources, "whatsapp_notifications_suspect": True}
    assert codes(replace(OK, recording_sources=src)) == ["whatsapp_notifications_off"]


def test_no_whatsapp_recordings():
    assert codes(replace(OK, whatsapp_uploaded_any=0)) == ["no_whatsapp_recordings"]
    src = {**OK.recording_sources, "whatsapp_recording": False}
    assert build_issues(replace(OK, whatsapp_uploaded_any=0, recording_sources=src), NOW) == []


@pytest.mark.parametrize("sources", [None, {}, {"phone_calls": "cube"}])
def test_setup_not_reported(sources):
    [i] = build_issues(replace(OK, recording_sources=sources), NOW)
    assert (i.code, i.severity, i.title) == ("setup_not_reported", "low", "Phone setup not reported — app may be outdated")


@pytest.mark.parametrize("current,latest,outdated", [
    ("1.2", "1.4", True), ("1.3.1", "1.4.0", True), ("1.4.0", "1.4", False), ("1.4", "1.4.0", True),
    ("1.5", "1.4", False), (None, "1.4", False), ("seed", "1.4", False), ("1.2", None, False),
])
def test_app_outdated(office_settings, current, latest, outdated):
    office_settings(latest_app_version=latest)
    issues = build_issues(replace(OK, app_version=current), NOW)
    assert [i.code for i in issues] == (["app_outdated"] if outdated else [])
    if outdated:
        assert issues[0].title == f"App version {current} — latest is {latest}"


def test_issues_sorted_by_severity():
    i = replace(OK, status="offline", last_seen_at=NOW - timedelta(hours=1), too_large=1,
                whatsapp_calls_any=0, answered_calls=10, recordings=9, missing=1)
    assert [(x.code, x.severity) for x in build_issues(i, NOW)] == [
        ("offline", "high"), ("recording_upload_failed", "medium"), ("recording_gaps", "low"),
        ("no_whatsapp_calls", "low")]


@pytest.mark.parametrize("minutes,text", [
    (0, "0 min"), (45, "45 min"), (60, "1 h"), (135, "2 h 15 min"), (24 * 60, "1 day"), (4 * 24 * 60 + 5, "4 days"),
])
def test_format_duration(minutes, text):
    assert format_duration(timedelta(minutes=minutes)) == text


def test_format_seen():
    assert format_seen(at(MON, 9, 5), NOW) == "today, 9:05 AM"
    assert format_seen(at(date(2026, 11, 13), 14, 10), NOW) == "Fri 13 Nov, 2:10 PM"


# ---------- the numbers on /admin/health ----------

@pytest.fixture
def db(clean_db):
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture
def make_agent(make_user):
    def make(name, seen=None):
        a = make_user(role="agent", name=name)
        a.device_id = add_device(a.id, last_synced_at=seen)
        return a
    return make


def seen(agent, when):
    s = SessionLocal()
    s.query(models.Device).filter(models.Device.id == agent.device_id).update(
        {models.Device.last_synced_at: when})
    s.commit()
    s.close()


def health(db, now, **kw):
    return {a.name: a for a in health_service.health_report(db, now=now, **kw).agents}


def test_offline_counts_minutes_rate_and_checks_today(db, make_agent):
    a = make_agent("Asha", seen=at(MON, 9, 0))
    # 09:45 offline (episode 1, back 10:15), 10:15 online, 10:45 offline (open).
    job.run_status_check(db, at(MON, 9, 45))
    seen(a, at(MON, 10, 15))
    job.run_status_check(db, at(MON, 10, 15))
    job.run_status_check(db, at(MON, 10, 45))
    # A Friday episode and checks count for 7 days, not today.
    db.add(models.AgentOfflineEpisode(agent_id=a.id, started_at=at(date(2026, 11, 13), 11),
                                      detected_at=at(date(2026, 11, 13), 11, 45),
                                      ended_at=at(date(2026, 11, 13), 12), duration_minutes=60))
    db.add(models.AgentStatusCheck(agent_id=a.id, slot_at=at(date(2026, 11, 13), 11, 45),
                                   status="offline", created_at=NOW))
    db.commit()

    h = health(db, at(MON, 11, 0))["Asha"]
    assert (h.status, h.offline_since) == ("offline", at(MON, 10, 15))
    # Episode 1: 09:45 (office start; last seen 09:00) -> 10:15 = 30; episode 2 so far 10:15 -> 11:00 = 45.
    assert (h.offline_count_today, h.offline_minutes_today) == (2, 75)
    assert (h.offline_count_7d, h.online_rate_7d) == (3, 0.25)  # 1 of 4 checks online
    assert [(c.slot_at, c.status) for c in h.checks_today] == [
        (at(MON, 9, 45), "offline"), (at(MON, 10, 15), "online"), (at(MON, 10, 45), "offline")]
    assert h.checks_today[0].slot_at.utcoffset() == timedelta(hours=5, minutes=30)
    assert [i.code for i in h.issues][:1] == ["offline"]


def test_no_checks_means_no_rate(db, make_agent):
    make_agent("Asha", seen=at(MON, 11, 50))
    h = health(db, NOW)["Asha"]
    assert (h.offline_count_today, h.offline_minutes_today, h.offline_count_7d, h.online_rate_7d,
            h.checks_today) == (0, 0, 0, None, [])


def test_report_level_fields(db):
    r = health_service.health_report(db, now=NOW)
    assert (r.office_hours_now, r.offline_after_minutes, len(r.today_slots)) == (True, 30, 17)
    r = health_service.health_report(db, now=at(SUN, 12))
    assert (r.office_hours_now, r.today_slots, r.office_hours_today) == (False, [], None)
    sat = health_service.health_report(db, now=at(SAT, 20))
    assert len(sat.today_slots) == 12
    assert (sat.office_hours_today["start"], sat.office_hours_today["end"]) == (at(SAT, 9, 45), at(SAT, 15, 30))


@pytest.mark.parametrize("started,after", [
    (at(MON, 9, 44), True),
    (at(MON, 9, 45), False),
    (at(MON, 17, 59), False),
    (at(MON, 18, 0), True),
    (at(SAT, 15, 29), False),
    (at(SAT, 15, 30), True),
    (at(SUN, 12, 0), True),
])
def test_calls_after_hours_boundaries(db, make_agent, started, after):
    a = make_agent("Asha", seen=started)
    add_call(a, "outgoing", started, 60, status="uploaded", created_at=started)
    now = at(date(2026, 11, 23), 9, 0)  # the next Monday morning, within 7 days of all of them
    assert health(db, now)["Asha"].calls_after_hours_7d == (1 if after else 0)


def test_calls_after_hours_counts_answered_phone_calls_in_7_days_only(db, make_agent):
    a = make_agent("Asha", seen=NOW)
    sun = at(SUN - timedelta(days=7), 12)  # last Sunday 15 Nov
    add_call(a, "outgoing", sun, 60)                                   # counts
    add_call(a, "missed", sun + timedelta(minutes=1), 0)               # not answered
    add_call(a, "outgoing", sun + timedelta(minutes=2), 60, channel="whatsapp", client_key="w1")  # WhatsApp
    add_call(a, "outgoing", NOW - timedelta(days=8), 60)               # older than 7 days
    add_call(a, "outgoing", at(MON, 11, 0), 60)                        # office hours
    add_call(a, "incoming", at(MON, 7, 0), 60)                         # counts (before opening)
    assert health(db, NOW)["Asha"].calls_after_hours_7d == 2


def test_health_issues_from_real_data(db, make_agent):
    a = make_agent("Asha", seen=NOW - timedelta(minutes=5))
    for i in range(4):
        add_call(a, "outgoing", NOW - timedelta(days=1, minutes=i), 60, status="uploaded",
                 created_at=NOW - timedelta(days=1))
    add_call(a, "outgoing", NOW - timedelta(days=1, hours=1), 60, status="too_large",
             created_at=NOW - timedelta(days=1))
    h = health(db, NOW)["Asha"]
    # 4 of 5 = 80% coverage (good), so the gap is low and the medium upload failure comes first.
    assert [(i.code, i.title) for i in h.issues] == [
        ("recording_upload_failed", "1 recording failed to upload"),
        ("recording_gaps", "1 of 5 calls has no recording"),
        ("setup_not_reported", "Phone setup not reported — app may be outdated"),
    ]
