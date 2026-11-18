"""The derived call outcome: 'unanswered' for an outgoing call with 0 s (phone
and WhatsApp), otherwise the direction. Nothing stored changes.

Covers the rule itself (Python and SQL agree), the `outcome` field on
/admin/calls and /integrations/calls, the outcome=unanswered filter on the list
and the CSV export (Outcome is the export's last column), the unanswered_calls
stats, and the missed-call report's "no answer" callbacks following the same rule.
"""
import pytest

from app import models
from app.core.constants import call_outcome, is_unanswered, is_unanswered_sql
from app.db.session import SessionLocal
from app.services.call_service import EXPORT_HEADER
from conftest import add_call, ist
from test_admin_calls import calls, export, rows_of
from test_integrations import H, key  # noqa: F401  (key: fixture)


# ---------- the rule ----------

@pytest.mark.parametrize("direction,duration,outcome", [
    ("outgoing", 0, "unanswered"),
    (" Outgoing ", 0, "unanswered"),
    ("OUTGOING", None, "unanswered"),     # no duration = 0 s
    ("outgoing", -3, "unanswered"),       # a bad negative duration is no talk time
    ("outgoing", 1, "outgoing"),
    ("incoming", 0, "incoming"),
    ("missed", 0, "missed"),
    ("Rejected", 0, "rejected"),
    ("unknown", 0, "unknown"),            # a Cube-only WhatsApp call
    ("blocked", 0, "blocked"),
    (None, 0, ""),
])
def test_call_outcome(direction, duration, outcome):
    assert call_outcome(direction, duration) == outcome
    assert is_unanswered(direction, duration) is (outcome == "unanswered")


@pytest.mark.parametrize("direction,duration", [
    ("outgoing", 0), (" Outgoing ", 0), ("OUTGOING", None), ("outgoing", -3), ("outgoing", 1),
    ("incoming", 0), ("missed", 0), ("unknown", 0), (None, 0), (None, None),
])
def test_is_unanswered_python_and_sql_agree(clean_db, direction, duration):
    from sqlalchemy import Integer, String, literal, select

    from app.db.session import engine

    with engine.connect() as conn:
        got = conn.execute(select(is_unanswered_sql(
            literal(direction, String), literal(duration, Integer)))).scalar()
    assert bool(got) is is_unanswered(direction, duration)


# ---------- /admin/calls and the CSV export ----------

@pytest.fixture
def outcome_calls(agent):
    """Newest first: c1..c7. Unanswered: c1 (phone) and c4 (WhatsApp)."""
    t = lambda h: ist(2026, 3, 2, h)  # noqa: E731
    return agent, {
        "c7": add_call(agent, "incoming", t(9), 0),
        "c6": add_call(agent, "outgoing", t(10), 60),
        "c5": add_call(agent, "missed", t(11), 12),
        "c4": add_call(agent, "outgoing", t(12), 0, None, "Ravi",
                       channel="whatsapp", client_key="w1", source="notification"),
        "c3": add_call(agent, "unknown", t(13), 0, None, "Ravi",
                       channel="whatsapp", client_key="w2", source="cube"),
        "c2": add_call(agent, "outgoing", t(14), 30,
                       channel="whatsapp", client_key="w3", source="notification"),
        "c1": add_call(agent, "Outgoing", t(15), 0),
    }


def names(ids, body):
    by_id = {v: k for k, v in ids.items()}
    return [by_id[i["id"]] for i in body["items"]]


def test_list_items_carry_outcome_and_keep_direction(api, admin, outcome_calls):
    _, ids = outcome_calls
    items = calls(api, admin)["items"]
    assert [(i["direction"], i["outcome"]) for i in items] == [
        ("Outgoing", "unanswered"),   # direction stays exactly as stored
        ("outgoing", "outgoing"),
        ("unknown", "unknown"),
        ("outgoing", "unanswered"),   # WhatsApp: same rule
        ("missed", "missed"),
        ("outgoing", "outgoing"),
        ("incoming", "incoming"),     # incoming 0 s is not "unanswered"
    ]
    # Nothing was written: the stored rows are unchanged.
    db = SessionLocal()
    try:
        assert db.get(models.Call, ids["c1"]).direction == "Outgoing"
        assert db.get(models.Call, ids["c1"]).duration_sec == 0
    finally:
        db.close()


def test_list_filters_by_outcome(api, admin, outcome_calls):
    _, ids = outcome_calls
    body = calls(api, admin, outcome="unanswered")
    assert (names(ids, body), body["total"]) == (["c1", "c4"], 2)
    assert {i["outcome"] for i in body["items"]} == {"unanswered"}
    # Combines with the other filters.
    assert names(ids, calls(api, admin, outcome="unanswered", channel="whatsapp")) == ["c4"]
    assert names(ids, calls(api, admin, outcome="unanswered", channel="phone")) == ["c1"]
    assert names(ids, calls(api, admin, outcome="unanswered", search="Ravi")) == ["c4"]
    assert calls(api, admin, outcome="unanswered", direction="incoming")["total"] == 0
    # direction=outgoing still means every outgoing call, answered or not.
    assert calls(api, admin, direction="outgoing")["total"] == 4


@pytest.mark.parametrize("path", ["/admin/calls", "/admin/calls/export"])
@pytest.mark.parametrize("value", ["missed", "Unanswered", "nope"])
def test_unknown_outcome_filter_is_422(api, admin, outcome_calls, path, value):
    assert api.get(path, headers=admin.headers, params={"outcome": value}).status_code == 422


def test_export_has_outcome_last_and_filters_by_it(api, admin, outcome_calls):
    rows = rows_of(export(api, admin))
    assert rows[0] == EXPORT_HEADER
    assert EXPORT_HEADER[-1] == "Outcome" and len(EXPORT_HEADER) == 9
    assert EXPORT_HEADER[:8] == [  # earlier columns keep their positions
        "Date & time (IST)", "Agent", "Phone/Contact", "Direction", "Duration", "Recording",
        "Channel", "Contact name"]
    assert [(r[3], r[8]) for r in rows[1:]] == [
        ("Outgoing", "unanswered"), ("outgoing", "outgoing"), ("unknown", "unknown"),
        ("outgoing", "unanswered"), ("missed", "missed"), ("outgoing", "outgoing"),
        ("incoming", "incoming"),
    ]
    rows = rows_of(export(api, admin, outcome="unanswered"))
    assert [(r[6], r[8]) for r in rows[1:]] == [("phone", "unanswered"), ("whatsapp", "unanswered")]
    assert export(api, admin, outcome="unanswered", direction="missed").status_code == 204


# ---------- stats ----------

def test_stats_count_unanswered_and_keep_totals(api, admin, outcome_calls, new_agent):
    agent, _ = outcome_calls
    other = new_agent(name="Binu")
    add_call(other, "incoming", ist(2026, 3, 2, 9), 60)

    rows = {r["user_id"]: r for r in api.get("/admin/stats", headers=admin.headers).json()}
    mine = rows[agent.id]
    assert (mine["total_calls"], mine["unanswered_calls"]) == (7, 2)
    assert mine["total_minutes"] == 1.5  # 60 s + 30 s: unanswered calls add nothing
    assert mine["by_channel"]["phone"] == {
        "total_calls": 4, "total_minutes": 1.0, "missed_calls": 1, "unanswered_calls": 1}
    assert mine["by_channel"]["whatsapp"] == {
        "total_calls": 3, "total_minutes": 0.5, "missed_calls": 0, "unanswered_calls": 1}
    assert rows[other.id]["unanswered_calls"] == 0

    s = api.get("/admin/stats/summary", headers=admin.headers).json()
    # Unanswered calls stay in total_calls and are not missed calls.
    assert (s["total_calls"], s["missed_calls"], s["unanswered_calls"]) == (8, 1, 2)
    assert s["missed_call_rate"] == 0.125
    assert s["by_channel"]["phone"]["unanswered_calls"] == 1
    assert s["by_channel"]["whatsapp"]["unanswered_calls"] == 1


# ---------- /integrations/calls ----------

def test_integration_calls_carry_outcome(api, key, outcome_calls):  # noqa: F811
    _, ids = outcome_calls
    body = api.get("/integrations/calls", headers=H).json()
    got = {i["id"]: (i["type"], i["outcome"]) for i in body["items"]}
    assert got[ids["c1"]] == ("outgoing", "unanswered")
    assert got[ids["c4"]] == ("outgoing", "unanswered")
    assert got[ids["c6"]] == ("outgoing", "outgoing")
    assert got[ids["c3"]] == ("unknown", "unknown")
    one = api.get(f"/integrations/calls/{ids['c1']}", headers=H).json()
    assert (one["type"], one["outcome"]) == ("outgoing", "unanswered")


# ---------- the missed-call report ----------

def test_no_answer_callbacks_are_exactly_the_unanswered_ones(api, admin, agent):
    # Three missed calls, each called back: 0 s (no answer), 40 s, and 0 s on WhatsApp.
    for i, (dur, whatsapp) in enumerate([(0, False), (40, False), (0, True)]):
        number = f"+91980000010{i}"
        wa = lambda k: {"channel": "whatsapp", "client_key": k} if whatsapp else {}  # noqa: E731
        add_call(agent, "missed", ist(2026, 3, 3, 10, i), 0, number, **wa(f"m{i}"))
        add_call(agent, "outgoing", ist(2026, 3, 3, 11, i), dur, number, **wa(f"o{i}"))

    report = api.get("/admin/stats/missed-callbacks", headers=admin.headers,
                     params={"from": "2026-03-03T00:00:00", "to": "2026-03-03T23:59:59"}).json()
    summary = report["summary"]
    assert (summary["called_back"], summary["connected_callbacks"]) == (3, 1)

    unanswered = calls(api, admin, outcome="unanswered")
    assert unanswered["total"] == 2 == summary["called_back"] - summary["connected_callbacks"]
    no_answer = {e["call_id"] for c in report["cases"] if c["connected"] is False
                 for e in c["events"] if e["type"] == "outgoing"}
    assert no_answer == {i["id"] for i in unanswered["items"]}
