"""GET /admin/stats, /admin/stats/summary, /admin/stats/missed-callbacks and
/admin/health: a known dataset in, exact numbers out."""
from datetime import datetime, timedelta, timezone

import pytest

from app import models
from app.services.health_service import recording_badge
from app.core.constants import IST
from app.db.session import SessionLocal
from app.services import stats_service
from conftest import add_call, add_device


def get(api, admin, path, **params):
    res = api.get(path, headers=admin.headers, params=params)
    assert res.status_code == 200, res.text
    return res.json()


NO_WHATSAPP = {"total_calls": 0, "total_minutes": 0.0, "missed_calls": 0, "unanswered_calls": 0}


# /admin/health fields for an agent with no WhatsApp calls and no reported sources.
NO_WHATSAPP_HEALTH = {
    "whatsapp_answered_calls": 0, "whatsapp_recordings": 0, "whatsapp_missing": 0,
    "whatsapp_uploading": 0, "whatsapp_coverage": None, "whatsapp_recording_badge": "no_calls",
    "recording_sources": None, "app_version": None, "contacts_permission": None,
}
# New-style fields checked separately (status, offline stats, issues).
STATUS_FIELDS = ("status", "offline_since", "app_active", "offline_count_today",
                 "offline_minutes_today", "offline_count_7d", "online_rate_7d",
                 "calls_after_hours_7d", "checks_today", "issues",
                 # device_status (tests/test_device_status.py); model etc. come from pairing here
                 "app_build", "android_version", "sdk_int", "manufacturer", "model",
                 "permissions", "missing_permissions", "device_status_at")


def split_status(a: dict) -> dict:
    """Pop the status fields off an /admin/health agent and return them."""
    return {k: a.pop(k) for k in STATUS_FIELDS}


def phone_only(rows):
    """/admin/stats rows of a dataset with only phone calls, by_channel checked
    (phone holds the totals, whatsapp is empty) and removed."""
    out = []
    for r in rows:
        r = dict(r)
        ch = r.pop("by_channel")
        assert ch["whatsapp"] == NO_WHATSAPP
        assert (ch["phone"]["total_calls"], ch["phone"]["total_minutes"]) == (r["total_calls"], r["total_minutes"])
        out.append(r)
    return out


# ---------- /admin/stats ----------

def test_stats_per_agent_totals(api, admin, sample_calls):
    s = sample_calls
    body = get(api, admin, "/admin/stats")
    assert sorted(phone_only(body), key=lambda r: r["total_calls"]) == [
        {"user_id": s.binu.id, "total_calls": 2, "total_minutes": 12.1, "unanswered_calls": 0},  # 725 s
        {"user_id": s.asha.id, "total_calls": 3, "total_minutes": 2.6, "unanswered_calls": 0},   # 155 s
    ]


def test_stats_empty_and_agents_without_calls(api, admin, new_agent):
    new_agent()
    assert get(api, admin, "/admin/stats") == []


# ---------- /admin/stats/summary ----------

def ist_day(days_ago, hour=10, minute=0, now=None):
    d = (now or datetime.now(IST)).astimezone(IST).date() - timedelta(days=days_ago)
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=IST)


# A fixed clock late in the IST day, so "today" calls at 9-11am are always in
# the past (the summary never counts calls after now).
FIXED_NOW = datetime(2026, 3, 15, 23, 30, tzinfo=IST)


@pytest.fixture
def fixed_clock(monkeypatch):
    real = stats_service.summary
    monkeypatch.setattr(stats_service, "summary", lambda db, **kw: real(db, **{"now": FIXED_NOW, **kw}))
    return FIXED_NOW


def test_summary_known_dataset(api, admin, new_agent, fixed_clock):
    asha, binu = new_agent(name="Asha"), new_agent(name="Binu")

    def day(days_ago, hour=10, minute=0):
        return ist_day(days_ago, hour, minute, now=fixed_clock)

    add_call(asha, "outgoing", day(0, 10), 100)
    add_call(asha, "missed", day(0, 11), 0)
    add_call(asha, "incoming", day(2, 10), 50)
    add_call(asha, "outgoing", day(20, 10), 30)    # counted in totals, outside the trend
    add_call(binu, "Missed", day(0, 9), 0)          # missed, any case
    add_call(binu, " rejected ", day(1, 10), 0)     # rejected counts as missed
    add_call(binu, "outgoing", day(13, 0, 0), 0)    # first trend day, at midnight IST
    add_call(binu, "outgoing", day(14, 23, 59), 0)  # the day before the trend
    add_call(binu, "outgoing", fixed_clock + timedelta(minutes=1), 0)  # after now: never counted

    body = get(api, admin, "/admin/stats/summary")
    assert set(body) == {"total_calls", "top_caller", "avg_duration_seconds", "missed_calls",
                         "missed_call_rate", "unanswered_calls", "by_channel", "daily_counts"}
    assert body["by_channel"] == {"phone": {"total_calls": 8, "total_minutes": 3.0, "missed_calls": 3,
                                            "unanswered_calls": 2},
                                  "whatsapp": NO_WHATSAPP}
    # Binu's two 0 s outgoing calls (the future one is never counted); still in total_calls.
    assert body["unanswered_calls"] == 2
    assert body["total_calls"] == 8
    # 4 calls each: tie broken by name.
    assert body["top_caller"] == {"user_id": asha.id, "name": "Asha", "call_count": 4}
    assert body["avg_duration_seconds"] == 60.0  # (100 + 50 + 30) / 3, zero-length calls skipped
    assert body["missed_calls"] == 3
    assert body["missed_call_rate"] == 0.375

    daily = body["daily_counts"]
    assert len(daily) == 14
    assert [d["date"] for d in daily] == [day(13 - i).date().isoformat() for i in range(14)]
    expected = [0] * 14
    expected[13], expected[12], expected[11], expected[0] = 3, 1, 1, 1
    assert [d["count"] for d in daily] == expected


def test_summary_top_caller_by_count(api, admin, new_agent):
    asha, binu = new_agent(name="Asha"), new_agent(name="Binu")
    add_call(asha)
    add_call(binu)
    add_call(binu)
    assert get(api, admin, "/admin/stats/summary")["top_caller"] == {
        "user_id": binu.id, "name": "Binu", "call_count": 2}


def test_summary_rate_rounding(api, admin, agent):
    add_call(agent, "missed", duration=0)
    add_call(agent, "outgoing", duration=10)
    add_call(agent, "outgoing", duration=11)
    body = get(api, admin, "/admin/stats/summary")
    assert body["missed_call_rate"] == 0.3333
    assert body["avg_duration_seconds"] == 10.5


def test_summary_empty(api, admin):
    body = get(api, admin, "/admin/stats/summary")
    assert {k: v for k, v in body.items() if k != "daily_counts"} == {
        "total_calls": 0, "top_caller": None, "avg_duration_seconds": 0.0,
        "missed_calls": 0, "missed_call_rate": 0.0, "unanswered_calls": 0,
        "by_channel": {"phone": NO_WHATSAPP, "whatsapp": NO_WHATSAPP},
    }
    assert [d["count"] for d in body["daily_counts"]] == [0] * 14


def test_summary_and_callback_report_agree_on_missed(api, admin, agent):
    directions = ("missed", "MISSED", "Rejected", " rejected", "blocked", "incoming", "outgoing")
    for i, direction in enumerate(directions):  # one customer each, so one case each
        add_call(agent, direction, ist_day(2, 10), 0, number=f"900000000{i}")
    summary = get(api, admin, "/admin/stats/summary")
    report = get(api, admin, "/admin/stats/missed-callbacks")
    assert summary["missed_calls"] == 4
    assert report["summary"]["missed_cases"] == 4


@pytest.mark.parametrize("direction,missed", [
    ("missed", True), ("Missed", True), (" REJECTED ", True), ("rejected", True),
    ("blocked", False), ("incoming", False), ("outgoing", False), ("", False), (None, False),
])
def test_is_missed_python_and_sql_agree(clean_db, direction, missed):
    from sqlalchemy import literal, select

    from app.core.constants import is_missed, is_missed_sql
    from app.db.session import engine

    assert is_missed(direction) is missed
    with engine.connect() as conn:
        assert bool(conn.execute(select(is_missed_sql(literal(direction)))).scalar()) is missed


# ---------- /admin/stats/missed-callbacks ----------

def at(days, hour, minute=0):
    d = datetime.now(IST) - timedelta(days=days)
    return d.replace(hour=hour, minute=minute, second=0, microsecond=0)


def test_missed_callbacks_known_dataset(api, admin, new_agent):
    asha, binu = new_agent(name="Asha"), new_agent(name="Binu")
    # Asha: called back fast + connected; called back after 1h, not connected;
    # customer rang again; never called back.
    add_call(asha, "missed", at(3, 10), 0, "9000000001")
    add_call(asha, "outgoing", at(3, 10, 3), 30, "9000000001")
    add_call(asha, "missed", at(3, 11), 0, "9000000002")
    add_call(asha, "outgoing", at(3, 12), 0, "9000000002")
    add_call(asha, "missed", at(4, 9), 0, "9000000003")
    add_call(asha, "incoming", at(4, 9, 30), 20, "9000000003")
    add_call(asha, "missed", at(5, 9), 0, "9000000004")
    # Binu: rejected then called back in 20 min; one still waiting.
    add_call(binu, "rejected", at(3, 10), 0, "9000000005")
    add_call(binu, "outgoing", at(3, 10, 20), 50, "9000000005")
    waiting_id = add_call(binu, "missed", datetime.now(timezone.utc) - timedelta(hours=2), 0,
                          "9000000006", contact_name="Meena")

    r = get(api, admin, "/admin/stats/missed-callbacks")
    assert set(r) == {"summary", "buckets", "per_agent", "waiting", "cases_total", "cases"}
    assert r["summary"] == {
        "missed_cases": 6, "called_back": 3, "called_back_pct": 50.0,
        "connected_callbacks": 2, "customer_called_again": 1, "not_called_back": 1,
        "waiting": 1, "median_callback_seconds": 1200.0,
    }
    assert r["buckets"] == {"under_5m": 1, "5_30m": 1, "30m_2h": 1, "2h_24h": 0}
    assert r["per_agent"] == [
        {"agent_id": asha.id, "agent_name": "Asha", "missed_cases": 4, "called_back": 2,
         "called_back_pct": 50.0, "connected_callbacks": 1, "customer_called_again": 1,
         "median_callback_seconds": 1890.0, "waiting": 0},
        {"agent_id": binu.id, "agent_name": "Binu", "missed_cases": 2, "called_back": 1,
         "called_back_pct": 50.0, "connected_callbacks": 1, "customer_called_again": 0,
         "median_callback_seconds": 1200.0, "waiting": 1},
    ]
    [w] = r["waiting"]
    assert set(w) == {"id", "agent_id", "agent_name", "customer_number", "contact_name", "channel",
                      "first_missed_at", "attempts", "waiting_seconds", "events"}
    assert (w["id"], w["agent_name"], w["customer_number"], w["contact_name"], w["attempts"]) == (
        waiting_id, "Binu", "9000000006", "Meena", 1)
    assert r["cases_total"] == 6
    assert {c["status"] for c in r["cases"]} == {
        "called_back", "customer_called_again", "not_called_back", "waiting"}
    assert set(r["cases"][0]) == {"id", "agent_id", "agent_name", "customer_number", "contact_name",
                                  "channel", "status", "first_missed_at", "attempts", "callback_seconds",
                                  "connected", "resolved_seconds", "events"}

    # agent_id narrows everything to one agent.
    r = get(api, admin, "/admin/stats/missed-callbacks", agent_id=binu.id)
    assert r["summary"]["missed_cases"] == 2
    assert [p["agent_name"] for p in r["per_agent"]] == ["Binu"]


def test_missed_callbacks_empty(api, admin):
    assert get(api, admin, "/admin/stats/missed-callbacks") == {
        "summary": {"missed_cases": 0, "called_back": 0, "called_back_pct": 0.0,
                    "connected_callbacks": 0, "customer_called_again": 0, "not_called_back": 0,
                    "waiting": 0, "median_callback_seconds": None},
        "buckets": {"under_5m": 0, "5_30m": 0, "30m_2h": 0, "2h_24h": 0},
        "per_agent": [], "waiting": [], "cases_total": 0, "cases": [],
    }


def test_missed_callbacks_from_after_to_is_400(api, admin):
    res = api.get("/admin/stats/missed-callbacks", headers=admin.headers,
                  params={"from": "2026-02-02T00:00:00", "to": "2026-02-01T00:00:00"})
    assert res.status_code == 400
    assert res.json() == {"detail": "'from' must be before 'to'"}


def test_missed_callbacks_from_in_future_is_400(api, admin):
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    res = api.get("/admin/stats/missed-callbacks", headers=admin.headers, params={"from": future})
    assert res.status_code == 400
    assert res.json() == {"detail": "'from' cannot be in the future"}


def test_missed_callbacks_naive_dates_are_ist(api, admin, agent):
    miss = at(3, 10)
    add_call(agent, "missed", miss, 0, "9000000001")
    naive = miss.replace(tzinfo=None)
    fmt = "%Y-%m-%dT%H:%M:%S"
    r = get(api, admin, "/admin/stats/missed-callbacks",
            **{"from": naive.strftime(fmt), "to": naive.strftime(fmt)})
    assert r["summary"]["missed_cases"] == 1  # from/to inclusive, read as IST
    r = get(api, admin, "/admin/stats/missed-callbacks",
            **{"from": (naive + timedelta(minutes=1)).strftime(fmt)})
    assert r["summary"]["missed_cases"] == 0


def test_missed_callbacks_malformed_agent_id_is_422(api, admin):
    res = api.get("/admin/stats/missed-callbacks", headers=admin.headers, params={"agent_id": "nope"})
    assert res.status_code == 422
    assert res.json() == {"detail": "agent_id must be a valid UUID"}


def test_missed_callbacks_unknown_agent_id_is_empty(api, admin):
    import uuid
    r = get(api, admin, "/admin/stats/missed-callbacks", agent_id=str(uuid.uuid4()))
    assert (r["summary"]["missed_cases"], r["cases"]) == (0, [])


def test_future_dated_calls_are_not_counted(api, admin, new_agent):
    """A phone with a wrong clock can send calls dated in the future: they stay
    out of every report until their time comes."""
    now = datetime.now(timezone.utc)
    a = new_agent(name="Asha")
    add_call(a, "outgoing", now - timedelta(days=1), 120, "9000000001",
             status="uploaded", created_at=now - timedelta(hours=2))
    add_call(a, "outgoing", now + timedelta(days=2), 600, "9000000002", status="uploaded")
    add_call(a, "missed", now + timedelta(hours=3), 0, "9000000003")

    assert phone_only(get(api, admin, "/admin/stats")) == [
        {"user_id": a.id, "total_calls": 1, "total_minutes": 2.0, "unanswered_calls": 0}]
    s = get(api, admin, "/admin/stats/summary")
    assert (s["total_calls"], s["missed_calls"], s["avg_duration_seconds"],
            s["top_caller"]["call_count"], sum(d["count"] for d in s["daily_counts"])) == (
        1, 0, 120.0, 1, 1)
    r = get(api, admin, "/admin/stats/missed-callbacks",
            to=(now + timedelta(days=5)).isoformat())  # a 'to' past now is fine
    assert (r["summary"]["missed_cases"], r["waiting"]) == (0, [])
    [h] = get(api, admin, "/admin/health")["agents"]
    assert (h["answered_calls"], h["recordings"]) == (1, 1)
    assert datetime.fromisoformat(h["last_call_at"]) == now - timedelta(days=1)


# ---------- /admin/health ----------

def set_heartbeat(device_id, when):
    db = SessionLocal()
    db.query(models.Device).filter(models.Device.id == device_id).update(
        {models.Device.last_synced_at: when})
    db.commit()
    db.close()


def test_health_known_dataset(api, admin, new_agent, make_user, frozen_clock):
    now = frozen_clock(datetime(2026, 11, 16, 12, 0, tzinfo=IST))  # a Monday, office hours
    old = now - timedelta(hours=2)  # received long enough ago to count as missing

    # Asha: 4 answered (3 uploaded), 1 still uploading, plus calls that never count.
    asha = new_agent(name="Asha")
    add_call(asha, "outgoing", now - timedelta(hours=20), 60, status="uploaded", created_at=old)
    add_call(asha, "incoming", now - timedelta(days=2), 60, status="uploaded", created_at=old)
    add_call(asha, "Outgoing", now - timedelta(days=3), 60, status="uploaded", created_at=old)
    add_call(asha, "incoming", now - timedelta(days=4), 45, status="pending", created_at=old)
    asha_last_call = now - timedelta(minutes=15)
    add_call(asha, "incoming", asha_last_call, 30, status="pending", created_at=now - timedelta(minutes=10))
    add_call(asha, "missed", now - timedelta(days=1), 0, created_at=old)
    add_call(asha, "outgoing", now - timedelta(days=1), 0, created_at=old)  # unanswered outgoing
    add_call(asha, "incoming", now - timedelta(days=10), 100, created_at=old)  # outside 7 days
    set_heartbeat(asha.device_id, now - timedelta(hours=30))

    # Binu: all 5 recorded, but nothing heard from the phone for 80h (no heartbeat).
    binu = new_agent(name="Binu")
    binu_seen = now - timedelta(hours=80)
    binu_last_call = now - timedelta(days=4)
    for i in range(5):
        add_call(binu, "outgoing", binu_last_call - timedelta(minutes=i), 60,
                 status="uploaded", created_at=binu_seen)

    # Chitra: never set up a phone.
    make_user(role="agent", name="Chitra")

    # Dev: disabled, so not listed at all.
    dev = make_user(role="agent", name="Dev", is_active=False)
    dev.device_id = add_device(dev.id)
    add_call(dev, created_at=old)

    # Esha: exactly 80% coverage, recent heartbeat.
    esha = new_agent(name="Esha")
    for status in ("uploaded",) * 4 + ("not_found",):
        add_call(esha, "incoming", now - timedelta(days=1), 10, status=status, created_at=old)
    set_heartbeat(esha.device_id, now - timedelta(hours=1))

    # Farid: answered calls, no recordings at all.
    farid = new_agent(name="Farid")
    for _ in range(2):
        add_call(farid, "outgoing", now - timedelta(days=1), 10, status="pending", created_at=old)
    set_heartbeat(farid.device_id, now - timedelta(hours=24))  # exactly 24h: stale

    body = get(api, admin, "/admin/health")
    assert set(body) == {"days", "generated_at", "office_hours_now", "offline_after_minutes",
                         "today_slots", "office_hours_today", "agents"}
    assert (body["days"], body["office_hours_now"], body["offline_after_minutes"]) == (7, True, 30)
    assert len(body["today_slots"]) == 17
    window = {k: datetime.fromisoformat(v) for k, v in body["office_hours_today"].items()}
    assert window["start"] == datetime.fromisoformat(body["today_slots"][0])
    assert (window["end"] - window["start"]) == timedelta(hours=8, minutes=15)
    gen = datetime.fromisoformat(body["generated_at"])
    assert gen.utcoffset() == timedelta(hours=5, minutes=30)
    assert gen == now

    agents = {a["name"]: a for a in body["agents"]}
    assert [a["name"] for a in body["agents"]] == ["Asha", "Binu", "Chitra", "Esha", "Farid"]

    def times(a):
        return {k: datetime.fromisoformat(a.pop(k)) if a[k] else a.pop(k)
                for k in ("last_synced_at", "last_call_at")}

    st = {name: split_status(x) for name, x in agents.items()}
    assert {n: x["status"] for n, x in st.items()} == {
        "Asha": "offline", "Binu": "offline", "Chitra": "never_synced", "Esha": "offline",
        "Farid": "offline"}
    assert datetime.fromisoformat(st["Asha"]["offline_since"]) == now - timedelta(hours=30)
    assert st["Chitra"]["offline_since"] is None
    assert [i["code"] for i in st["Chitra"]["issues"]] == ["never_synced"]
    assert st["Asha"]["issues"][0]["title"] == "Offline for 1 day"
    assert st["Esha"]["issues"][0]["title"] == "Offline for 1 h"

    a = agents["Asha"]
    assert times(a) == {"last_synced_at": now - timedelta(hours=30), "last_call_at": asha_last_call}
    assert a == {"user_id": asha.id, "name": "Asha", "answered_calls": 4, "recordings": 3,
                 "missing": 1, "uploading": 1, "coverage": 0.75, "recording_badge": "low",
                 **NO_WHATSAPP_HEALTH}

    b = agents["Binu"]
    assert times(b) == {"last_synced_at": binu_seen, "last_call_at": binu_last_call}
    assert b == {"user_id": binu.id, "name": "Binu", "answered_calls": 5, "recordings": 5,
                 "missing": 0, "uploading": 0, "coverage": 1.0, "recording_badge": "good",
                 **NO_WHATSAPP_HEALTH}

    assert agents["Chitra"] == {
        "user_id": agents["Chitra"]["user_id"], "name": "Chitra", "answered_calls": 0,
        "recordings": 0, "missing": 0, "uploading": 0, "coverage": None,
        "recording_badge": "no_calls", "last_synced_at": None, "last_call_at": None,
        **NO_WHATSAPP_HEALTH,
    }

    e = agents["Esha"]
    assert (e["answered_calls"], e["recordings"], e["missing"], e["coverage"],
            e["recording_badge"]) == (5, 4, 1, 0.8, "good")

    f = agents["Farid"]
    assert (f["answered_calls"], f["recordings"], f["missing"], f["coverage"],
            f["recording_badge"]) == (2, 0, 2, 0.0, "none")

    # A narrower window drops Binu's calls (4 days old) but keeps his sync state.
    body = get(api, admin, "/admin/health", days=3)
    b = {x["name"]: x for x in body["agents"]}["Binu"]
    assert body["days"] == 3
    assert (b["answered_calls"], b["coverage"], b["recording_badge"], b["status"]) == (
        0, None, "no_calls", "offline")


def test_health_heartbeat_beats_call_time(api, admin, new_agent):
    a = new_agent(name="Asha")
    now = datetime.now(timezone.utc)
    add_call(a, created_at=now - timedelta(minutes=5))
    set_heartbeat(a.device_id, now - timedelta(hours=100))
    [row] = get(api, admin, "/admin/health")["agents"]
    # A heartbeat, even an old one, is preferred over a newer call.
    assert datetime.fromisoformat(row["last_synced_at"]) == now - timedelta(hours=100)


def test_health_empty(api, admin):
    body = get(api, admin, "/admin/health")
    assert (body["days"], body["agents"]) == (7, [])


@pytest.mark.parametrize("days", [0, 91, "x"])
def test_health_days_bounds_are_422(api, admin, days):
    assert api.get("/admin/health", headers=admin.headers, params={"days": days}).status_code == 422


@pytest.mark.parametrize("answered,recordings,badge", [
    (0, 0, "no_calls"), (5, 0, "none"), (5, 3, "low"), (5, 4, "good"), (10, 10, "good"),
])
def test_recording_badge(answered, recordings, badge):
    assert recording_badge(answered, recordings) == badge


# ---------- WhatsApp calls in stats and health ----------

def test_stats_split_by_channel(api, admin, new_agent):
    a, b = new_agent(name="Asha"), new_agent(name="Binu")
    add_call(a, "outgoing", duration=120)
    add_call(a, "missed", duration=0)
    add_call(a, "incoming", duration=60, channel="whatsapp", client_key="w1")
    add_call(a, "missed", duration=9, channel="whatsapp", client_key="w2")  # ring time: not talk time
    add_call(a, "unknown", duration=30, channel="whatsapp", client_key="w3", source="cube")  # talk, not missed
    add_call(b, "outgoing", duration=600, channel="whatsapp", client_key="w4")

    rows = {r["user_id"]: r for r in get(api, admin, "/admin/stats")}
    assert rows[a.id] == {"user_id": a.id, "total_calls": 5, "total_minutes": 3.5, "unanswered_calls": 0,
                          "by_channel": {
        "phone": {"total_calls": 2, "total_minutes": 2.0, "missed_calls": 1, "unanswered_calls": 0},
        "whatsapp": {"total_calls": 3, "total_minutes": 1.5, "missed_calls": 1, "unanswered_calls": 0}}}
    assert rows[b.id] == {"user_id": b.id, "total_calls": 1, "total_minutes": 10.0, "unanswered_calls": 0,
                          "by_channel": {
        "phone": NO_WHATSAPP,
        "whatsapp": {"total_calls": 1, "total_minutes": 10.0, "missed_calls": 0, "unanswered_calls": 0}}}

    s = get(api, admin, "/admin/stats/summary")
    assert (s["total_calls"], s["missed_calls"], s["missed_call_rate"]) == (6, 2, 0.3333)
    assert s["avg_duration_seconds"] == 202.5  # (120 + 60 + 30 + 600) / 4
    assert s["by_channel"] == {
        "phone": {"total_calls": 2, "total_minutes": 2.0, "missed_calls": 1, "unanswered_calls": 0},
        "whatsapp": {"total_calls": 4, "total_minutes": 11.5, "missed_calls": 1, "unanswered_calls": 0}}
    assert sum(d["count"] for d in s["daily_counts"]) == 6  # the trend counts both channels


def test_health_coverage_split_by_channel(api, admin, new_agent):
    a = new_agent(name="Asha")
    old = datetime.now(timezone.utc) - timedelta(hours=3)  # past the upload grace period
    add_call(a, "outgoing", duration=60, status="uploaded", created_at=old)
    add_call(a, "incoming", duration=60, created_at=old)  # phone: missing
    add_call(a, "incoming", duration=60, status="uploaded", created_at=old, channel="whatsapp", client_key="w1")
    add_call(a, "outgoing", duration=60, created_at=old, channel="whatsapp", client_key="w2")  # missing
    add_call(a, "outgoing", duration=60, channel="whatsapp", client_key="w3",
             started_at=datetime.now(timezone.utc) - timedelta(minutes=5))  # ended < 30 min ago: uploading
    add_call(a, "unknown", duration=30, status="uploaded", created_at=old,
             channel="whatsapp", client_key="w4", source="cube")  # not an answered call
    add_call(a, "missed", duration=0, channel="whatsapp", client_key="w5")
    sources = {"phone_calls": "dialer", "whatsapp_tracking": True, "whatsapp_recording": True,
               "notification_access": False}
    assert api.post("/sync/heartbeat", headers=a.headers,
                    json={"recording_sources": sources}).status_code == 200

    [h] = get(api, admin, "/admin/health")["agents"]
    assert (h["answered_calls"], h["recordings"], h["missing"], h["uploading"], h["coverage"],
            h["recording_badge"]) == (2, 1, 1, 0, 0.5, "low")
    assert (h["whatsapp_answered_calls"], h["whatsapp_recordings"], h["whatsapp_missing"],
            h["whatsapp_uploading"], h["whatsapp_coverage"], h["whatsapp_recording_badge"]) == (
        2, 1, 1, 1, 0.5, "low")
    assert h["recording_sources"] == {**sources, "whatsapp_notifications_suspect": None}  # not reported
    assert h["app_active"] is True and h["status"] in ("online", "off_hours")  # just sent a heartbeat


def test_health_reports_sources_of_the_active_phone_only(api, admin, new_agent):
    a = new_agent(name="Asha")
    api.post("/sync/heartbeat", headers=a.headers, json={"recording_sources": {"phone_calls": "cube"}})
    add_device(a.id, recording_sources={"phone_calls": "dialer"},
               deactivated_at=datetime.now(timezone.utc))  # a replaced phone
    [h] = get(api, admin, "/admin/health")["agents"]
    assert h["recording_sources"] == {"phone_calls": "cube", "whatsapp_tracking": None,
                                      "whatsapp_recording": None, "notification_access": None,
                                      "whatsapp_notifications_suspect": None}


@pytest.mark.parametrize("value", [True, False, None])
def test_health_reports_notifications_suspect(api, admin, new_agent, value):
    a = new_agent(name="Asha")
    sources = {"phone_calls": "dialer", "whatsapp_tracking": True, "notification_access": True}
    if value is not None:
        sources["whatsapp_notifications_suspect"] = value
    api.post("/sync/heartbeat", headers=a.headers, json={"recording_sources": sources})
    [h] = get(api, admin, "/admin/health")["agents"]
    assert h["recording_sources"]["whatsapp_notifications_suspect"] is value
