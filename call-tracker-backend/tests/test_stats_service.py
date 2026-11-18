"""Unit tests for app.services.stats_service, called directly with a DB session
(no HTTP), on the known datasets from test_stats.py. Time is pinned with `now`
/ trend_end, so every number (and every trend date) is exact. The API
behaviour is pinned separately in test_stats.py."""
import ast
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.core.constants import IST
from app.db.session import SessionLocal
from app.services import stats_service
from app.services.errors import ValidationFailed
from app.services.stats_service import (
    FROM_AFTER_TO, TREND_DAYS, CallTotals, ChannelTotals, DailyCount, Summary, TopCaller,
    call_totals, daily_counts, ist_day_range, ist_day_start, summary,
)
from conftest import add_call, add_device, ist

NOW = datetime(2026, 3, 15, 12, 0, tzinfo=IST)  # 06:30 UTC
TODAY = date(2026, 3, 15)


@pytest.fixture
def db(clean_db):
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def make_agent(make_user):
    """An agent with a bare device row; no pairing, no HTTP."""
    def make(name=None):
        a = make_user(role="agent", name=name)
        a.device_id = add_device(a.id)
        return a
    return make


def day(days_ago, hour=10, minute=0):
    d = TODAY - timedelta(days=days_ago)
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=IST)


def counts(*pairs):
    """14 zeros (oldest first) with the given (days_ago, count) set."""
    out = [0] * TREND_DAYS
    for days_ago, n in pairs:
        out[TREND_DAYS - 1 - days_ago] = n
    return out


def test_service_does_not_import_fastapi():
    tree = ast.parse(Path(stats_service.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "fastapi" not in imported and "starlette" not in imported


# ---------- agent_totals (/admin/stats) ----------


NO_WHATSAPP = {"total_calls": 0, "total_minutes": 0.0, "missed_calls": 0, "unanswered_calls": 0}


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

def test_agent_totals_known_dataset(db, sample_calls):
    s = sample_calls
    assert sorted(phone_only(stats_service.agent_totals(db)), key=lambda r: r["total_calls"]) == [
        {"user_id": s.binu.id, "total_calls": 2, "total_minutes": 12.1, "unanswered_calls": 0},  # 725 s
        {"user_id": s.asha.id, "total_calls": 3, "total_minutes": 2.6, "unanswered_calls": 0},   # 155 s
    ]


def test_agent_totals_range_and_agent(db, sample_calls):
    s = sample_calls
    # 12-13 Jan IST: c3 (Asha, missed, 0 s) and c4 (Binu, 600 s).
    since, until = ist(2026, 1, 12), ist(2026, 1, 14)
    assert sorted(phone_only(stats_service.agent_totals(db, since=since, until=until)),
                  key=lambda r: r["total_minutes"]) == [
        {"user_id": s.asha.id, "total_calls": 1, "total_minutes": 0.0, "unanswered_calls": 0},
        {"user_id": s.binu.id, "total_calls": 1, "total_minutes": 10.0, "unanswered_calls": 0},
    ]
    assert phone_only(stats_service.agent_totals(db, agent_id=uuid.UUID(s.asha.id))) == [
        {"user_id": s.asha.id, "total_calls": 3, "total_minutes": 2.6, "unanswered_calls": 0}]
    assert stats_service.agent_totals(db, agent_id=uuid.uuid4()) == []


# ---------- summary (/admin/stats/summary) ----------

@pytest.fixture
def summary_calls(make_agent):
    """The /admin/stats/summary dataset from test_stats.py, relative to TODAY."""
    asha, binu = make_agent("Asha"), make_agent("Binu")
    add_call(asha, "outgoing", day(0, 10), 100)
    add_call(asha, "missed", day(0, 11), 0)
    add_call(asha, "incoming", day(2, 10), 50)
    add_call(asha, "outgoing", day(20, 10), 30)    # in totals, outside the trend
    add_call(binu, "Missed", day(0, 9), 0)          # missed, any case
    add_call(binu, " rejected ", day(1, 10), 0)     # rejected counts as missed
    add_call(binu, "outgoing", day(13, 0, 0), 0)    # first trend day, at midnight IST
    add_call(binu, "outgoing", day(14, 23, 59), 0)  # the day before the trend
    return asha, binu


def test_summary_known_dataset(db, summary_calls):
    asha, _ = summary_calls
    s = summary(db, now=NOW)
    assert s == Summary(
        total_calls=8,
        top_caller=TopCaller(user_id=asha.id, name="Asha", call_count=4),  # 4-4 tie: by name
        avg_duration_seconds=60.0,  # (100 + 50 + 30) / 3, zero-length calls skipped
        missed_calls=3,
        missed_call_rate=0.375,
        unanswered_calls=2,  # Binu's two 0 s outgoing calls
        by_channel={"phone": ChannelTotals(8, 3.0, 3, 2), "whatsapp": ChannelTotals()},  # 180 s
        daily_counts=[DailyCount(date=f"2026-03-{d:02d}", count=n) for d, n in zip(
            range(2, 16), counts((13, 1), (2, 1), (1, 1), (0, 3)))],
    )


def test_summary_trend_end_defaults_to_today_in_india(db, summary_calls):
    # 20:00 UTC on the 14th is already 01:30 on the 15th in India.
    late = datetime(2026, 3, 14, 20, 0, tzinfo=timezone.utc)
    assert summary(db, now=late).daily_counts[-1].date == "2026-03-15"
    assert summary(db, now=late) == summary(db, trend_end=TODAY, now=late)


def test_summary_per_agent(db, summary_calls):
    asha, binu = summary_calls
    s = summary(db, agent_id=uuid.UUID(binu.id), now=NOW)
    assert (s.total_calls, s.top_caller, s.avg_duration_seconds, s.missed_calls,
            s.missed_call_rate) == (4, TopCaller(binu.id, "Binu", 4), 0.0, 2, 0.5)
    assert [d.count for d in s.daily_counts] == counts((13, 1), (1, 1), (0, 1))

    s = summary(db, agent_id=uuid.UUID(asha.id), now=NOW)
    assert (s.total_calls, s.top_caller, s.avg_duration_seconds, s.missed_calls,
            s.missed_call_rate) == (4, TopCaller(asha.id, "Asha", 4), 60.0, 1, 0.25)
    assert [d.count for d in s.daily_counts] == counts((2, 1), (0, 2))


def test_summary_date_range(db, summary_calls):
    asha, _ = summary_calls
    # From midnight IST two days ago: Asha 3 (100 s, missed, 50 s), Binu 2 (both missed).
    expected = CallTotals(total_calls=5, top_caller=TopCaller(asha.id, "Asha", 3),
                          avg_duration_seconds=75.0, missed_calls=3, missed_call_rate=0.6,
                          unanswered_calls=0,
                          by_channel={"phone": ChannelTotals(5, 2.5, 3), "whatsapp": ChannelTotals()})
    assert call_totals(db, since=ist_day_start(TODAY - timedelta(days=2))) == expected
    # A naive datetime is India time.
    assert call_totals(db, since=datetime(2026, 3, 13)) == expected
    # until is exclusive: up to (not including) midnight IST today drops today's 3 calls.
    t = call_totals(db, until=ist_day_start(TODAY))
    assert (t.total_calls, t.missed_calls, t.avg_duration_seconds) == (5, 1, 40.0)


def test_summary_for_a_daily_report(db, summary_calls):
    """What a daily report job would call: one IST day, one agent, a 7-day trend."""
    asha, _ = summary_calls
    since, until = ist_day_range(TODAY)
    s = summary(db, since=since, until=until, agent_id=uuid.UUID(asha.id),
                trend_end=TODAY, trend_days=7)
    assert (s.total_calls, s.missed_calls, s.missed_call_rate, s.avg_duration_seconds) == (
        2, 1, 0.5, 100.0)
    assert [(d.date, d.count) for d in s.daily_counts] == [
        ("2026-03-09", 0), ("2026-03-10", 0), ("2026-03-11", 0), ("2026-03-12", 0),
        ("2026-03-13", 1), ("2026-03-14", 0), ("2026-03-15", 2)]


def test_summary_empty(db):
    s = summary(db, now=NOW)
    assert (s.total_calls, s.top_caller, s.avg_duration_seconds, s.missed_calls,
            s.missed_call_rate) == (0, None, 0.0, 0, 0.0)
    assert [d.count for d in s.daily_counts] == [0] * 14
    assert (s.daily_counts[0].date, s.daily_counts[-1].date) == ("2026-03-02", "2026-03-15")


# ---------- IST day boundaries ----------

@pytest.fixture
def boundary_calls(make_agent):
    """Calls either side of midnight India time around 10 Mar 2026. Midnight IST
    is 18:30 UTC the day before, so UTC dates would put these in the wrong day."""
    a = make_agent("Asha")
    for when in (
        datetime(2026, 3, 9, 23, 59, 59, tzinfo=IST),  # 9th  (18:29:59 UTC on the 9th)
        datetime(2026, 3, 10, 0, 0, 0, tzinfo=IST),    # 10th (18:30 UTC on the 9th)
        datetime(2026, 3, 10, 5, 29, tzinfo=IST),      # 10th (23:59 UTC on the 9th)
        datetime(2026, 3, 10, 23, 59, 59, tzinfo=IST), # 10th
        datetime(2026, 3, 11, 0, 0, 0, tzinfo=IST),    # 11th (18:30 UTC on the 10th)
    ):
        add_call(a, "outgoing", when, 10)
    return a


def test_ist_day_range():
    since, until = ist_day_range(date(2026, 3, 10))
    assert since == datetime(2026, 3, 9, 18, 30, tzinfo=timezone.utc)
    assert until == datetime(2026, 3, 10, 18, 30, tzinfo=timezone.utc)


def test_daily_counts_use_ist_days(db, boundary_calls):
    assert daily_counts(db, date(2026, 3, 8), date(2026, 3, 12)) == [
        DailyCount("2026-03-08", 0), DailyCount("2026-03-09", 1), DailyCount("2026-03-10", 3),
        DailyCount("2026-03-11", 1), DailyCount("2026-03-12", 0)]
    assert daily_counts(db, date(2026, 3, 10), date(2026, 3, 10)) == [DailyCount("2026-03-10", 3)]
    assert daily_counts(db, date(2026, 3, 11), date(2026, 3, 10)) == []


def test_totals_for_one_ist_day(db, boundary_calls):
    since, until = ist_day_range(date(2026, 3, 10))
    assert call_totals(db, since=since, until=until).total_calls == 3
    # Back-to-back days count every call exactly once.
    days = [date(2026, 3, 9), date(2026, 3, 10), date(2026, 3, 11)]
    assert [call_totals(db, since=s, until=u).total_calls
            for s, u in map(ist_day_range, days)] == [1, 3, 1]


def test_trend_window_ends_at_ist_midnight(db, boundary_calls):
    # Trend ending on the 10th: the call at 00:00 IST on the 11th is not in it.
    s = summary(db, trend_end=date(2026, 3, 10), trend_days=2)
    assert [(d.date, d.count) for d in s.daily_counts] == [("2026-03-09", 1), ("2026-03-10", 3)]


# ---------- missed_callback_report (/admin/stats/missed-callbacks) ----------

def at(days, hour, minute=0):
    return (NOW - timedelta(days=days)).replace(hour=hour, minute=minute)


@pytest.fixture
def callback_calls(make_agent):
    """The /admin/stats/missed-callbacks dataset from test_stats.py, relative to NOW."""
    asha, binu = make_agent("Asha"), make_agent("Binu")
    add_call(asha, "missed", at(3, 10), 0, "9000000001")
    add_call(asha, "outgoing", at(3, 10, 3), 30, "9000000001")   # called back in 3 min
    add_call(asha, "missed", at(3, 11), 0, "9000000002")
    add_call(asha, "outgoing", at(3, 12), 0, "9000000002")       # after 1h, not connected
    add_call(asha, "missed", at(4, 9), 0, "9000000003")
    add_call(asha, "incoming", at(4, 9, 30), 20, "9000000003")   # customer rang again
    add_call(asha, "missed", at(5, 9), 0, "9000000004")          # never called back
    add_call(binu, "rejected", at(3, 10), 0, "9000000005")
    add_call(binu, "outgoing", at(3, 10, 20), 50, "9000000005")  # 20 min
    waiting_id = add_call(binu, "missed", NOW - timedelta(hours=2), 0, "9000000006",
                          contact_name="Meena")
    return asha, binu, waiting_id


def test_missed_callbacks_known_dataset(db, callback_calls):
    asha, binu, waiting_id = callback_calls
    r = stats_service.missed_callback_report(db, now=NOW)
    assert r["summary"] == {
        "missed_cases": 6, "called_back": 3, "called_back_pct": 50.0,
        "connected_callbacks": 2, "customer_called_again": 1, "not_called_back": 1,
        "waiting": 1, "median_callback_seconds": 1200.0,
    }
    assert r["buckets"] == {"under_5m": 1, "5_30m": 1, "30m_2h": 1, "2h_24h": 0}
    assert [(p["agent_name"], p["missed_cases"], p["median_callback_seconds"])
            for p in r["per_agent"]] == [("Asha", 4, 1890.0), ("Binu", 2, 1200.0)]
    [w] = r["waiting"]
    assert (w["id"], w["agent_name"], w["contact_name"], w["waiting_seconds"]) == (
        waiting_id, "Binu", "Meena", 7200)
    assert r["cases_total"] == 6

    r = stats_service.missed_callback_report(db, agent_id=uuid.UUID(binu.id), now=NOW)
    assert (r["summary"]["missed_cases"], [p["agent_name"] for p in r["per_agent"]]) == (2, ["Binu"])
    assert stats_service.missed_callback_report(db, agent_id=uuid.uuid4(), now=NOW)["cases"] == []


def test_missed_callbacks_range(db, callback_calls):
    # Only cases whose first miss is on day -3 (from/to inclusive, naive = IST).
    day3 = at(3, 0).replace(tzinfo=None)
    r = stats_service.missed_callback_report(
        db, from_=day3, to=day3 + timedelta(hours=23, minutes=59), now=NOW)
    assert (r["summary"]["missed_cases"], r["summary"]["called_back"]) == (3, 3)
    # The waiting list ignores the range: it is every case still open now.
    assert len(r["waiting"]) == 1


def test_missed_callbacks_default_window_is_30_days(db, make_agent):
    a = make_agent()
    add_call(a, "missed", NOW - timedelta(days=29), 0, "9000000001")
    add_call(a, "missed", NOW - timedelta(days=31), 0, "9000000002")
    assert stats_service.missed_callback_report(db, now=NOW)["summary"]["missed_cases"] == 1


def test_missed_callbacks_from_after_to(db):
    with pytest.raises(ValidationFailed) as e:
        stats_service.missed_callback_report(
            db, from_=datetime(2026, 2, 2), to=datetime(2026, 2, 1), now=NOW)
    assert e.value.message == FROM_AFTER_TO == "'from' must be before 'to'"


def test_missed_callbacks_from_in_future(db):
    from app.services.stats_service import FROM_IN_FUTURE
    with pytest.raises(ValidationFailed) as e:
        stats_service.missed_callback_report(db, from_=NOW + timedelta(minutes=1), now=NOW)
    assert e.value.message == FROM_IN_FUTURE == "'from' cannot be in the future"
    # Wins over "after to", and a naive from is India time.
    with pytest.raises(ValidationFailed) as e:
        stats_service.missed_callback_report(
            db, from_=datetime(2026, 3, 15, 12, 1), to=datetime(2026, 3, 1), now=NOW)
    assert e.value.message == FROM_IN_FUTURE
    # from == now is fine.
    assert stats_service.missed_callback_report(db, from_=NOW, now=NOW)["cases"] == []


# ---------- calls dated in the future (wrong phone clock) ----------

def test_future_calls_are_never_counted(db, summary_calls):
    asha, binu = summary_calls
    add_call(binu, "outgoing", NOW + timedelta(minutes=1), 500)
    add_call(binu, "missed", NOW + timedelta(days=2), 0)
    add_call(binu, "outgoing", NOW + timedelta(days=40), 900)

    # The known dataset's numbers, unchanged (Binu would otherwise top the list).
    s = summary(db, now=NOW)
    assert (s.total_calls, s.top_caller, s.avg_duration_seconds, s.missed_calls) == (
        8, TopCaller(asha.id, "Asha", 4), 60.0, 3)
    assert sorted((r["total_calls"], r["total_minutes"])
                  for r in stats_service.agent_totals(db, now=NOW)) == [(4, 0.0), (4, 3.0)]
    # An explicit range past now stops at now too.
    assert call_totals(db, since=NOW, until=NOW + timedelta(days=60), now=NOW).total_calls == 0
    # A trend running past today shows nothing on days still to come.
    assert [d.count for d in daily_counts(db, TODAY, TODAY + timedelta(days=2), now=NOW)] == [3, 0, 0]
    # Once their time comes, they count.
    later = NOW + timedelta(days=3)
    assert call_totals(db, now=later).total_calls == 10


def test_missed_callbacks_ignore_future_calls(db, callback_calls):
    asha, _, _ = callback_calls
    add_call(asha, "missed", NOW + timedelta(hours=1), 0, "9000000099")       # future miss
    add_call(asha, "outgoing", NOW + timedelta(minutes=30), 60, "9000000004")  # future "callback"
    r = stats_service.missed_callback_report(db, now=NOW)
    assert (r["summary"]["missed_cases"], r["summary"]["called_back"], r["summary"]["waiting"]) == (
        6, 3, 1)
    # A 'to' after now reads as now (no 400, same report).
    r2 = stats_service.missed_callback_report(db, to=NOW + timedelta(days=5), now=NOW)
    assert r2["summary"] == r["summary"] and r2["cases_total"] == 6


# ---------- durations: missed / rejected / blocked are 0 seconds ----------

def test_ring_time_is_not_talk_time(db, make_agent):
    """Rows stored before ingest zeroed ring time (or written some other way)
    can still carry a duration on a missed call; no figure counts it."""
    a = make_agent("Asha")
    add_call(a, "outgoing", day(1), 100)
    add_call(a, "incoming", day(1), 50)
    add_call(a, "outgoing", day(1), 0)          # unanswered: no talk time
    add_call(a, "Missed", day(1), 40)           # ring time, any case
    add_call(a, " rejected ", day(1), 20)
    add_call(a, "BLOCKED", day(1), 15)
    add_call(a, None, day(1), 30)               # unknown direction: its duration counts

    t = call_totals(db, now=NOW)
    # Same denominator as before: calls with talk time > 0 (100, 50, 30), not all 7.
    assert (t.total_calls, t.avg_duration_seconds, t.missed_calls) == (7, 60.0, 2)
    assert t.unanswered_calls == 1  # the 0 s outgoing call
    assert phone_only(stats_service.agent_totals(db, now=NOW)) == [
        {"user_id": a.id, "total_calls": 7, "total_minutes": 3.0, "unanswered_calls": 1}]  # 180 s, not 255


@pytest.mark.parametrize("direction,duration,seconds", [
    ("outgoing", 90, 90), ("incoming", 5, 5), ("missed", 12, 0), ("Rejected", 7, 0),
    (" blocked ", 3, 0), (None, 4, 4), ("outgoing", None, 0),
])
def test_talk_seconds_sql(clean_db, direction, duration, seconds):
    from sqlalchemy import Integer, String, literal, select

    from app.core.constants import is_no_recording_direction, talk_seconds_sql
    from app.db.session import engine

    with engine.connect() as conn:
        got = conn.execute(select(talk_seconds_sql(
            literal(direction, String), literal(duration, Integer)))).scalar()
    assert got == seconds
    # Agrees with the Python rule ingest uses.
    assert (seconds == 0) == (is_no_recording_direction(direction) or not duration)


# ---------- top caller ----------

def test_top_caller_tie_same_name_goes_to_lowest_agent_id(db, make_agent):
    twins = [make_agent("Asha") for _ in range(3)]
    for a in twins:
        add_call(a, "outgoing", day(1), 10)
        add_call(a, "outgoing", day(2), 10)
    make_agent("Aarav")  # sorts first by name, but has no calls
    lowest = min(twins, key=lambda a: uuid.UUID(a.id))
    for _ in range(3):  # the same answer every time
        assert call_totals(db, now=NOW).top_caller == TopCaller(lowest.id, "Asha", 2)
    # More calls still beats name and id.
    highest = max(twins, key=lambda a: uuid.UUID(a.id))
    add_call(highest, "outgoing", day(3), 10)
    assert call_totals(db, now=NOW).top_caller == TopCaller(highest.id, "Asha", 3)


@pytest.mark.parametrize("direction,expected", [
    ("incoming", True), (" Outgoing ", True), ("missed", False), ("rejected", False),
    ("blocked", False), ("voicemail", False), ("Other", False), ("answered_elsewhere", False),
    ("", False), (None, False),
])
def test_needs_recording_python_and_sql_agree(clean_db, direction, expected):
    from sqlalchemy import String, literal, select

    from app.core.constants import needs_recording, needs_recording_sql
    from app.db.session import engine

    with engine.connect() as conn:
        got = conn.execute(select(needs_recording_sql(literal(direction, String)))).scalar()
    assert got is expected
    assert needs_recording(direction) is expected
