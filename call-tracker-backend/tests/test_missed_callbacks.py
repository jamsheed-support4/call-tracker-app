"""Missed-call callback report: GET /admin/stats/missed-callbacks."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import main
from app import models
from app.api.deps import require_admin
from app.db.session import SessionLocal
from app.services.missed_callbacks import name_key, phone_key

IST = timezone(timedelta(hours=5, minutes=30))
NUMBER = "+919645361976"


@pytest.fixture
def make_agent():
    created = []

    def make():
        db = SessionLocal()
        user = models.User(
            name=f"Agent {uuid.uuid4().hex[:6]}",
            email=f"agent-{uuid.uuid4().hex}@test.local",
            role="agent",
            is_active=True,
        )
        db.add(user)
        db.flush()
        device = models.Device(user_id=user.id)
        db.add(device)
        db.commit()
        ids = (user.id, device.id)
        db.close()
        created.append(ids)
        return ids

    yield make

    db = SessionLocal()
    for user_id, device_id in created:
        db.query(models.Call).filter(models.Call.user_id == user_id).delete()
        db.query(models.Device).filter(models.Device.id == device_id).delete()
        db.query(models.User).filter(models.User.id == user_id).delete()
    db.commit()
    db.close()


@pytest.fixture
def agent(make_agent):
    return make_agent()


@pytest.fixture
def client():
    main.app.dependency_overrides[require_admin] = lambda: None
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def add_call(agent, direction, at, duration=0, number=NUMBER, contact_name=None, channel="phone"):
    user_id, device_id = agent
    db = SessionLocal()
    key = uuid.uuid4().hex
    db.add(models.Call(
        device_id=device_id,
        user_id=user_id,
        client_call_id=f"wa:{key}" if channel == "whatsapp" else key,
        channel=channel,
        client_key=key if channel == "whatsapp" else None,
        phone_number=number,
        contact_name=contact_name,
        direction=direction,
        started_at=at,
        duration_sec=duration,
    ))
    db.commit()
    db.close()


def report(client, agent, start=None, end=None, channel=None):
    params = {"agent_id": agent[0]}
    if channel:
        params["channel"] = channel
    now = datetime.now(timezone.utc)
    params["from"] = (start or now - timedelta(days=10)).isoformat()
    params["to"] = (end or now).isoformat()
    res = client.get("/admin/stats/missed-callbacks", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def days_ago_at(days, hour, minute):
    d = datetime.now(IST) - timedelta(days=days)
    return d.replace(hour=hour, minute=minute, second=0, microsecond=0)


def test_phone_key_matches_formats():
    assert phone_key("+919645361976") == phone_key("09645361976") == phone_key("9645361976")
    assert phone_key("+91 96453-61976") == "9645361976"
    assert phone_key(None) == ""


def test_callback_two_minutes_later(client, agent):
    add_call(agent, "missed", days_ago_at(3, 11, 37))
    add_call(agent, "outgoing", days_ago_at(3, 11, 39), duration=45)

    r = report(client, agent)
    s = r["summary"]
    assert s["missed_cases"] == 1
    assert s["called_back"] == 1
    assert s["called_back_pct"] == 100.0
    assert s["connected_callbacks"] == 1
    assert s["median_callback_seconds"] == 120
    assert r["buckets"] == {"under_5m": 1, "5_30m": 0, "30m_2h": 0, "2h_24h": 0}
    assert r["per_agent"][0]["median_callback_seconds"] == 120


def test_number_formats_match(client, agent):
    add_call(agent, "Missed", days_ago_at(3, 10, 0), number="+919645361976")
    add_call(agent, "outgoing", days_ago_at(3, 10, 10), number="09645361976", duration=30)
    add_call(agent, "rejected", days_ago_at(2, 10, 0), number="9645361976")
    add_call(agent, "outgoing", days_ago_at(2, 10, 30), number="+91 96453 61976", duration=0)

    s = report(client, agent)["summary"]
    assert s["missed_cases"] == 2
    assert s["called_back"] == 2
    assert s["connected_callbacks"] == 1  # second callback didn't connect


def test_repeated_misses_are_one_case(client, agent):
    add_call(agent, "missed", days_ago_at(3, 9, 0))
    add_call(agent, "missed", days_ago_at(3, 9, 5))
    add_call(agent, "rejected", days_ago_at(3, 9, 20))
    add_call(agent, "outgoing", days_ago_at(3, 9, 30), duration=60)

    s = report(client, agent)["summary"]
    assert s["missed_cases"] == 1
    assert s["called_back"] == 1
    assert s["median_callback_seconds"] == 30 * 60  # from the FIRST miss


def test_repeated_misses_attempts_in_waiting_list(client, agent):
    now = datetime.now(timezone.utc)
    for minutes in (90, 80, 60):
        add_call(agent, "missed", now - timedelta(minutes=minutes), contact_name="Ravi")

    r = report(client, agent)
    assert r["summary"]["waiting"] == 1
    [w] = r["waiting"]
    assert w["attempts"] == 3
    assert w["contact_name"] == "Ravi"
    assert w["customer_number"] == NUMBER
    assert 90 * 60 - 5 <= w["waiting_seconds"] <= 90 * 60 + 60


def test_customer_called_again(client, agent):
    add_call(agent, "missed", days_ago_at(3, 14, 0))
    add_call(agent, "incoming", days_ago_at(3, 14, 20), duration=0)  # also missed-ish: not answered
    add_call(agent, "incoming", days_ago_at(3, 14, 30), duration=90)
    add_call(agent, "outgoing", days_ago_at(3, 15, 0), duration=30)  # after resolution

    r = report(client, agent)
    s = r["summary"]
    assert s["missed_cases"] == 1
    assert s["customer_called_again"] == 1
    assert s["called_back"] == 0
    assert r["per_agent"][0]["customer_called_again"] == 1


def test_no_callback_after_25_hours(client, agent):
    now = datetime.now(timezone.utc)
    add_call(agent, "missed", now - timedelta(hours=26))
    add_call(agent, "outgoing", now - timedelta(hours=1), duration=30)  # 25h later: too late

    s = report(client, agent)["summary"]
    assert s["missed_cases"] == 1
    assert s["not_called_back"] == 1
    assert s["called_back"] == 0
    assert s["waiting"] == 0


def test_unresolved_after_one_hour_is_waiting(client, agent):
    add_call(agent, "missed", datetime.now(timezone.utc) - timedelta(hours=1))

    r = report(client, agent)
    assert r["summary"]["waiting"] == 1
    assert r["summary"]["not_called_back"] == 0
    assert r["per_agent"][0]["waiting"] == 1


def test_callback_by_different_agent_does_not_count(client, make_agent):
    a, b = make_agent(), make_agent()
    add_call(a, "missed", days_ago_at(3, 11, 0))
    add_call(b, "outgoing", days_ago_at(3, 11, 5), duration=30)

    s = report(client, a)["summary"]
    assert s["missed_cases"] == 1
    assert s["called_back"] == 0
    assert s["not_called_back"] == 1


def test_outgoing_before_missed_does_not_count(client, agent):
    add_call(agent, "outgoing", days_ago_at(3, 11, 0), duration=30)
    add_call(agent, "missed", days_ago_at(3, 11, 5))

    s = report(client, agent)["summary"]
    assert s["missed_cases"] == 1
    assert s["called_back"] == 0
    assert s["not_called_back"] == 1


def test_callback_after_range_end_still_resolves(client, agent):
    miss = days_ago_at(3, 23, 50)
    add_call(agent, "missed", miss)
    add_call(agent, "outgoing", miss + timedelta(minutes=40), duration=30)

    # Range ends right after the miss; the callback is outside it.
    r = report(client, agent, start=miss - timedelta(hours=1), end=miss + timedelta(minutes=1))
    assert r["summary"]["called_back"] == 1
    assert r["buckets"]["30m_2h"] == 1


def test_from_to_filter_on_first_miss(client, agent):
    add_call(agent, "missed", days_ago_at(5, 10, 0))
    add_call(agent, "missed", days_ago_at(2, 10, 0))

    r = report(client, agent, start=days_ago_at(3, 0, 0))
    assert r["summary"]["missed_cases"] == 1


def test_waiting_list_ignores_date_range(client, agent):
    now = datetime.now(IST)
    add_call(agent, "missed", now - timedelta(hours=18))

    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    last_hour = now - timedelta(hours=1)
    for start in (today, last_hour):
        r = report(client, agent, start=start, end=now)
        assert len(r["waiting"]) == 1, start
        assert 18 * 3600 - 5 <= r["waiting"][0]["waiting_seconds"] <= 18 * 3600 + 60

    # The summary still follows from/to: the last hour holds no missed calls.
    assert report(client, agent, start=last_hour, end=now)["summary"]["missed_cases"] == 0


def test_callback_connected_follows_duration(client, make_agent):
    a, b = make_agent(), make_agent()
    add_call(a, "missed", days_ago_at(3, 10, 0))
    add_call(a, "outgoing", days_ago_at(3, 10, 5), duration=0)
    add_call(b, "missed", days_ago_at(3, 10, 0))
    add_call(b, "outgoing", days_ago_at(3, 10, 5), duration=40)

    for agent, connected in ((a, False), (b, True)):
        r = report(client, agent)
        [case] = r["cases"]
        assert case["status"] == "called_back"
        assert case["connected"] is connected
        assert case["callback_seconds"] == 300
        assert r["per_agent"][0]["connected_callbacks"] == int(connected)
        assert r["summary"]["connected_callbacks"] == int(connected)


def test_case_events_in_time_order(client, agent):
    times = [days_ago_at(2, 0, 37), days_ago_at(2, 0, 38), days_ago_at(2, 0, 42)]
    # Insert out of order: the timeline must still come back sorted.
    add_call(agent, "outgoing", days_ago_at(2, 9, 35), duration=130)
    for t, d in zip(reversed(times), ("missed", "Rejected", "missed")):
        add_call(agent, d, t)

    r = report(client, agent)
    assert r["cases_total"] == 1
    [case] = r["cases"]
    assert case["attempts"] == 3
    events = case["events"]
    assert [e["type"] for e in events] == ["missed", "rejected", "missed", "outgoing"]
    stamps = [datetime.fromisoformat(e["at"]) for e in events]
    assert stamps == sorted(stamps)
    assert events[-1]["duration_sec"] == 130
    assert case["id"] == events[0]["call_id"]
    assert case["resolved_seconds"] == case["callback_seconds"] == (8 * 60 + 58) * 60


def test_cases_respect_agent_and_range(client, make_agent):
    a, b = make_agent(), make_agent()
    add_call(a, "missed", days_ago_at(5, 10, 0), number="9000000001")
    add_call(a, "missed", days_ago_at(2, 10, 0), number="9000000002")
    add_call(b, "missed", days_ago_at(2, 10, 0), number="9000000003")

    r = report(client, a)
    assert r["cases_total"] == 2
    assert {c["agent_id"] for c in r["cases"]} == {a[0]}
    # Newest first.
    assert [c["customer_number"] for c in r["cases"]] == ["9000000002", "9000000001"]

    r = report(client, a, start=days_ago_at(3, 0, 0))
    assert [c["customer_number"] for c in r["cases"]] == ["9000000002"]
    r = report(client, a, start=days_ago_at(6, 0, 0), end=days_ago_at(4, 0, 0))
    assert [c["customer_number"] for c in r["cases"]] == ["9000000001"]


# ---------- WhatsApp: no-number calls matched by contact name, channel filter ----------

def wa(agent, direction, at, duration=0, number=None, contact_name="Ravi Kumar"):
    add_call(agent, direction, at, duration, number=number, contact_name=contact_name, channel="whatsapp")


def test_name_key_trims_and_ignores_case():
    assert name_key("  Ravi   KUMAR ") == name_key("ravi kumar") == "ravi kumar"
    assert name_key(None) == name_key("   ") == ""


def test_whatsapp_no_number_called_back_by_name(client, agent):
    wa(agent, "missed", days_ago_at(3, 10, 0), contact_name="Ravi Kumar")
    wa(agent, "outgoing", days_ago_at(3, 10, 5), duration=40, contact_name="  ravi KUMAR ")
    r = report(client, agent)
    assert r["summary"]["missed_cases"] == r["summary"]["called_back"] == 1
    [case] = r["cases"]
    assert (case["status"], case["channel"], case["customer_number"], case["contact_name"],
            case["callback_seconds"], case["connected"]) == (
        "called_back", "whatsapp", None, "  ravi KUMAR ", 300, True)


def test_whatsapp_no_number_customer_called_again_by_name(client, agent):
    wa(agent, "missed", days_ago_at(3, 10, 0))
    wa(agent, "incoming", days_ago_at(3, 11, 0), duration=30)
    [case] = report(client, agent)["cases"]
    assert case["status"] == "customer_called_again"


def test_whatsapp_callback_with_number_resolves_name_case(client, agent):
    # The miss had no number; the agent's WhatsApp callback to the same name has one.
    wa(agent, "missed", days_ago_at(3, 10, 0))
    wa(agent, "outgoing", days_ago_at(3, 10, 2), duration=20, number=NUMBER)
    [case] = report(client, agent)["cases"]
    assert case["status"] == "called_back"


def test_name_match_needs_whatsapp_and_the_same_agent(client, make_agent):
    a, b = make_agent(), make_agent()
    wa(a, "missed", days_ago_at(3, 10, 0))
    add_call(a, "outgoing", days_ago_at(3, 10, 5), duration=30, number="+919811111111",
             contact_name="Ravi Kumar")                      # a phone call: not a WhatsApp callback
    wa(b, "outgoing", days_ago_at(3, 10, 6), duration=30)   # another agent
    wa(a, "outgoing", days_ago_at(3, 10, 7), duration=30, contact_name="Ravi K")  # another name
    [case] = report(client, a)["cases"]
    assert (case["status"], case["channel"]) == ("not_called_back", "whatsapp")


def test_whatsapp_no_number_waits_then_not_called_back(client, agent):
    now = datetime.now(timezone.utc)
    wa(agent, "missed", now - timedelta(hours=30), contact_name="Old Lead")
    wa(agent, "missed", now - timedelta(hours=2), contact_name="New Lead")
    wa(agent, "missed", now - timedelta(hours=1), contact_name=" new lead")  # same case
    r = report(client, agent)
    s = r["summary"]
    assert (s["missed_cases"], s["not_called_back"], s["waiting"]) == (2, 1, 1)
    [w] = r["waiting"]
    assert (w["contact_name"], w["customer_number"], w["channel"], w["attempts"]) == (
        " new lead", None, "whatsapp", 2)


def test_whatsapp_call_without_number_or_name_is_left_out(client, agent):
    wa(agent, "missed", days_ago_at(3, 10, 0), contact_name=None)
    wa(agent, "missed", days_ago_at(2, 10, 0), contact_name="   ")
    assert report(client, agent)["summary"]["missed_cases"] == 0


def test_whatsapp_miss_with_number_still_matches_phone_callback(client, agent):
    wa(agent, "missed", days_ago_at(3, 10, 0), number="+91 96453 61976", contact_name="Asha")
    add_call(agent, "outgoing", days_ago_at(3, 10, 3), duration=25)  # phone, same last 10 digits
    r = report(client, agent)
    [case] = r["cases"]
    assert (case["status"], case["channel"], case["customer_number"]) == (
        "called_back", "whatsapp", "+91 96453 61976")
    assert r["summary"]["missed_cases"] == 1  # not also a name case


def test_channel_filter_uses_the_first_missed_call(client, agent):
    add_call(agent, "missed", days_ago_at(3, 9, 0))                                # phone case
    wa(agent, "missed", days_ago_at(3, 10, 0), number="+919822222222")            # WhatsApp case...
    add_call(agent, "outgoing", days_ago_at(3, 10, 4), duration=10, number="9822222222")  # ...phone callback
    wa(agent, "missed", days_ago_at(3, 11, 0))                                     # WhatsApp, by name
    assert report(client, agent)["summary"]["missed_cases"] == 3
    phone = report(client, agent, channel="phone")
    assert [c["channel"] for c in phone["cases"]] == ["phone"]
    whatsapp = report(client, agent, channel="whatsapp")
    assert sorted((c["customer_number"] or "", c["status"]) for c in whatsapp["cases"]) == [
        ("", "not_called_back"), ("+919822222222", "called_back")]
    assert whatsapp["summary"]["missed_cases"] == whatsapp["per_agent"][0]["missed_cases"] == 2


def test_channel_filter_rejects_unknown_channel(client, agent):
    res = client.get("/admin/stats/missed-callbacks", params={"channel": "sms"})
    assert res.status_code == 422
