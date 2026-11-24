"""GET /admin/calls (filters, sorting, paging) and GET /admin/calls/export (CSV)."""
import csv
import io
import uuid
from datetime import datetime

import pytest
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app import models
from app.services.call_service import EXPORT_HEADER, csv_safe
from app.core.constants import IST
from app.db.session import SessionLocal
from conftest import add_call, ist

CALL_KEYS = {"id", "phone_number", "contact_name", "direction", "started_at",
             "duration_sec", "recording_status", "agent_name", "channel", "source", "outcome",
             "recording_state", "is_group", "recording_reason"}


def calls(api, admin, **params):
    res = api.get("/admin/calls", headers=admin.headers, params=params)
    assert res.status_code == 200, res.text
    return res.json()


def order(api, admin, s, **params):
    """The page's calls as sample names (c1..c5)."""
    by_id = {v: k for k, v in s.ids.items()}
    body = calls(api, admin, **params)
    return [by_id[i["id"]] for i in body["items"]], body["total"]


# ---------- list ----------

def test_list_default_newest_first_and_shape(api, admin, sample_calls):
    s = sample_calls
    body = calls(api, admin)
    assert set(body) == {"items", "total"}
    assert body["total"] == 5
    assert order(api, admin, s) == (["c5", "c4", "c3", "c2", "c1"], 5)
    c1 = body["items"][-1]
    assert set(c1) == CALL_KEYS
    assert c1 == {
        "id": s.ids["c1"], "phone_number": "+919800000001", "contact_name": "Ravi Kumar",
        "direction": "outgoing", "started_at": c1["started_at"], "duration_sec": 125,
        "recording_status": "uploaded", "agent_name": "Asha", "channel": "phone", "source": None,
        "outcome": "outgoing", "recording_state": "uploaded", "is_group": None,
        "recording_reason": None,
    }
    assert datetime.fromisoformat(c1["started_at"]) == ist(2026, 1, 10, 9, 0)
    assert body["items"][3]["contact_name"] is None


def test_list_empty(api, admin):
    assert calls(api, admin) == {"items": [], "total": 0}


def test_filter_user(api, admin, sample_calls):
    s = sample_calls
    assert order(api, admin, s, user_id=s.asha.id) == (["c3", "c2", "c1"], 3)
    assert order(api, admin, s, user_id=s.binu.id) == (["c5", "c4"], 2)
    assert order(api, admin, s, user_id=str(uuid.uuid4())) == ([], 0)


def test_filter_direction_is_exact_value_any_case(api, admin, sample_calls, new_agent):
    s = sample_calls
    assert order(api, admin, s, direction="missed") == (["c3"], 1)
    assert order(api, admin, s, direction="outgoing") == (["c4", "c1"], 2)
    assert order(api, admin, s, direction="Missed") == (["c3"], 1)
    assert order(api, admin, s, direction="OUTGOING") == (["c4", "c1"], 2)
    assert order(api, admin, s, direction="miss") == ([], 0)  # whole value, not a substring


def test_filter_direction_any_case_in_data_and_export(api, admin, agent):
    upper = add_call(agent, "MISSED", ist(2026, 2, 3), 0)
    mixed = add_call(agent, "Missed", ist(2026, 2, 2), 0)
    add_call(agent, "rejected", ist(2026, 2, 1), 0)  # a separate value
    add_call(agent, " missed ", ist(2026, 1, 31), 0)  # not the exact value
    body = calls(api, admin, direction="missed")
    assert [i["id"] for i in body["items"]] == [upper, mixed]
    assert calls(api, admin, direction="rejected")["total"] == 1
    rows = rows_of(export(api, admin, direction="mIsSeD"))
    assert [r[3] for r in rows[1:]] == ["MISSED", "Missed"]


@pytest.mark.parametrize("term,expected", [
    ("0000003", ["c3"]),             # phone substring
    ("ravi", ["c1"]),                # contact, case-insensitive
    ("  meena  ", ["c5"]),           # trimmed
    ("%", ["c3"]),                   # LIKE wildcards match literally
    ("_", ["c3"]),
    ("+9198000", ["c4", "c3", "c2", "c1"]),
    ("   ", ["c5", "c4", "c3", "c2", "c1"]),  # blank = no filter
    ("zzz", []),
])
def test_search(api, admin, sample_calls, term, expected):
    assert order(api, admin, sample_calls, search=term)[0] == expected


def test_date_filters_naive_is_ist_and_inclusive(api, admin, sample_calls):
    s = sample_calls
    assert order(api, admin, s, start_date="2026-01-12T00:00:00")[0] == ["c5", "c4", "c3"]
    assert order(api, admin, s, end_date="2026-01-11T10:30:00")[0] == ["c2", "c1"]
    assert order(api, admin, s, start_date="2026-01-11T10:30:00",
                 end_date="2026-01-13T12:00:00")[0] == ["c4", "c3", "c2"]
    # 18:15 UTC == 23:45 IST: aware values are respected as given.
    assert order(api, admin, s, start_date="2026-01-14T18:15:00Z")[0] == ["c5"]
    assert order(api, admin, s, start_date="2026-01-14T18:15:01Z")[0] == []


def test_filters_combine(api, admin, sample_calls):
    s = sample_calls
    assert order(api, admin, s, user_id=s.asha.id, direction="outgoing", search="ravi",
                 start_date="2026-01-01T00:00:00") == (["c1"], 1)


def test_bad_date_is_422(api, admin):
    res = api.get("/admin/calls", headers=admin.headers, params={"start_date": "yesterday"})
    assert res.status_code == 422


@pytest.mark.parametrize("params,expected", [
    ({"sort_by": "started_at", "sort_dir": "asc"}, ["c1", "c2", "c3", "c4", "c5"]),
    ({"sort_by": "started_at", "sort_dir": "desc"}, ["c5", "c4", "c3", "c2", "c1"]),
    # Equal durations (c1, c5): newest first, in both directions.
    ({"sort_by": "duration_sec", "sort_dir": "asc"}, ["c3", "c2", "c5", "c1", "c4"]),
    ({"sort_by": "duration_sec", "sort_dir": "desc"}, ["c4", "c5", "c1", "c2", "c3"]),
    ({"sort_by": "duration_sec"}, ["c4", "c5", "c1", "c2", "c3"]),         # default dir desc
    ({"sort_by": "phone_number", "sort_dir": "asc"}, ["c1", "c2", "c3", "c4", "c5"]),  # unknown col -> started_at
    ({"sort_by": "duration_sec", "sort_dir": "ASC"}, ["c4", "c5", "c1", "c2", "c3"]),  # case-sensitive
])
def test_sorting(api, admin, sample_calls, params, expected):
    assert order(api, admin, sample_calls, **params)[0] == expected


def test_pagination(api, admin, sample_calls):
    s = sample_calls
    assert order(api, admin, s, limit=2) == (["c5", "c4"], 5)
    assert order(api, admin, s, limit=2, offset=2) == (["c3", "c2"], 5)
    assert order(api, admin, s, limit=2, offset=4) == (["c1"], 5)
    assert order(api, admin, s, offset=10) == ([], 5)
    assert order(api, admin, s, limit=500) == (["c5", "c4", "c3", "c2", "c1"], 5)


def test_pagination_stable_on_identical_timestamps(api, admin, agent):
    at = ist(2026, 3, 1, 10, 0)
    ids = sorted(add_call(agent, started_at=at) for _ in range(4))
    pages = [calls(api, admin, limit=1, offset=i)["items"][0]["id"] for i in range(4)]
    assert pages == ids  # ties broken by id


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}, {"limit": "x"}])
def test_pagination_bounds_are_422(api, admin, params):
    assert api.get("/admin/calls", headers=admin.headers, params=params).status_code == 422


@pytest.mark.parametrize("path", ["/admin/calls", "/admin/calls/export"])
def test_malformed_user_id_filter_is_422(api, admin, sample_calls, path):
    res = api.get(path, headers=admin.headers, params={"user_id": "nope"})
    assert res.status_code == 422
    assert res.json() == {"detail": "user_id must be a valid UUID"}


# ---------- CSV export ----------

def export(api, admin, **params):
    return api.get("/admin/calls/export", headers=admin.headers, params=params)


def rows_of(res):
    text = res.content.decode("utf-8")
    assert text.startswith("﻿")  # BOM for Excel
    return list(csv.reader(io.StringIO(text[1:])))


def test_export_headers_and_rows(api, admin, sample_calls):
    res = export(api, admin)
    assert res.status_code == 200
    assert res.headers["content-type"] == "text/csv; charset=utf-8"
    today = datetime.now(IST).date().isoformat()
    assert res.headers["content-disposition"] == f'attachment; filename="calls_{today}.csv"'

    rows = rows_of(res)
    assert rows[0] == EXPORT_HEADER == [
        "Date & time (IST)", "Agent", "Phone/Contact", "Direction", "Duration", "Recording",
        "Channel", "Contact name", "Outcome"]
    assert rows[1:] == [
        ["2026-01-14 23:45", "Binu", "Meena (+919811111111)", "incoming", "2:05", "No", "phone", "Meena",
         "incoming"],
        ["2026-01-13 12:00", "Binu", "'=HYPERLINK(\"x\") (+919800000004)", "outgoing", "10:00", "Yes",
         "phone", "'=HYPERLINK(\"x\")", "outgoing"],
        ["2026-01-12 11:00", "Asha", "50% Off_Shop (+919800000003)", "missed", "0:00", "No", "phone",
         "50% Off_Shop", "missed"],
        ["2026-01-11 10:30", "Asha", "Unknown (+919800000002)", "incoming", "0:30", "No", "phone", "",
         "incoming"],
        ["2026-01-10 09:00", "Asha", "Ravi Kumar (+919800000001)", "outgoing", "2:05", "Yes", "phone",
         "Ravi Kumar", "outgoing"],
    ]


def test_export_uses_same_filters(api, admin, sample_calls):
    s = sample_calls
    rows = rows_of(export(api, admin, user_id=s.asha.id, direction="outgoing"))
    assert [r[2] for r in rows[1:]] == ["Ravi Kumar (+919800000001)"]
    rows = rows_of(export(api, admin, search="%", start_date="2026-01-12T00:00:00"))
    assert [r[0] for r in rows[1:]] == ["2026-01-12 11:00"]


def test_export_nothing_matches_is_204(api, admin, sample_calls):
    res = export(api, admin, direction="nope")
    assert res.status_code == 204
    assert res.content == b""
    assert export(api, admin, user_id=str(uuid.uuid4())).status_code == 204


def test_export_empty_db_is_204(api, admin):
    assert export(api, admin).status_code == 204


def test_export_contact_and_phone_fallbacks(api, admin, agent):
    add_call(agent, number=None, contact_name=None, started_at=ist(2026, 1, 2, 8, 5))
    add_call(agent, number=None, contact_name="Only Name", started_at=ist(2026, 1, 1, 8, 5))
    rows = rows_of(export(api, admin))
    assert [r[2] for r in rows[1:]] == ["Unknown", "Only Name"]


def test_export_escapes_agent_and_contact(api, admin, new_agent):
    a = new_agent(name="@admin")
    add_call(a, contact_name="+cmd", number="+911")
    [row] = rows_of(export(api, admin))[1:]
    assert row[1] == "'@admin"
    assert row[2] == "'+cmd (+911)"


@pytest.mark.parametrize("direction", ["=1+1", "+cmd", "-2", "@SUM(A1)", "\tx", "\rx"])
def test_export_direction_is_escaped(api, admin, agent, direction):
    add_call(agent, direction=direction)
    [row] = rows_of(export(api, admin))[1:]
    assert row[3] == "'" + direction


def test_export_every_cell_is_escaped(api, admin, new_agent, monkeypatch):
    from app.services import call_service

    seen = []
    real = call_service.csv_safe
    monkeypatch.setattr(call_service, "csv_safe", lambda v: seen.append(v) or real(v))
    add_call(new_agent(name="Asha"), "outgoing", ist(2026, 1, 10, 9, 0), 125, "+911", "Ravi",
             status="uploaded")
    rows_of(export(api, admin))
    assert seen == ["2026-01-10 09:00", "Asha", "Ravi (+911)", "outgoing", "2:05", "Yes", "phone", "Ravi",
                    "outgoing"]


def test_export_negative_duration_shows_zero(api, admin, agent):
    add_call(agent, duration=-5, status="not_needed")
    [row] = rows_of(export(api, admin))[1:]
    assert row[4] == "0:00"


def test_export_streams_more_than_one_chunk(api, admin, agent):
    db = SessionLocal()
    db.execute(pg_insert(models.Call).values([{
        "device_id": agent.device_id, "user_id": agent.id, "client_call_id": f"bulk-{i}",
        "phone_number": f"+91{i:010d}", "direction": "outgoing",
        "started_at": ist(2026, 1, 1, 0, 0), "duration_sec": i, "recording_status": "pending",
    } for i in range(1203)]))
    db.commit()
    db.close()
    rows = rows_of(export(api, admin))
    assert len(rows) == 1 + 1203
    assert len({r[2] for r in rows[1:]}) == 1203


@pytest.mark.parametrize("value,expected", [
    ("=SUM(A1)", "'=SUM(A1)"),
    ("+91", "'+91"),
    ("-2", "'-2"),
    ("@x", "'@x"),
    ("\tx", "'\tx"),
    ("\rx", "'\rx"),
    ("Ravi", "Ravi"),
    ("", ""),
    (" =x", " =x"),  # only the first character is checked
    ("a=b", "a=b"),
])
def test_csv_safe(value, expected):
    assert csv_safe(value) == expected


# ---------- channels ----------

@pytest.fixture
def mixed_calls(agent):
    add_call(agent, "outgoing", ist(2026, 2, 1, 10), 60, contact_name="Ravi")
    add_call(agent, "incoming", ist(2026, 2, 1, 11), 90, "918943379345", "Asha",
             channel="whatsapp", client_key="w1", source="notification")
    add_call(agent, "unknown", ist(2026, 2, 1, 12), 30, None, None,
             channel="whatsapp", client_key="w2", source="cube")
    return agent


def test_list_items_carry_channel_and_source(api, admin, mixed_calls):
    items = calls(api, admin)["items"]
    assert [(i["channel"], i["source"], i["contact_name"], i["direction"]) for i in items] == [
        ("whatsapp", "cube", None, "unknown"),
        ("whatsapp", "notification", "Asha", "incoming"),
        ("phone", None, "Ravi", "outgoing"),
    ]


def test_list_filters_by_channel(api, admin, mixed_calls):
    assert calls(api, admin)["total"] == 3
    phone = calls(api, admin, channel="phone")
    assert (phone["total"], {i["channel"] for i in phone["items"]}) == (1, {"phone"})
    wa = calls(api, admin, channel="whatsapp")
    assert (wa["total"], {i["channel"] for i in wa["items"]}) == (2, {"whatsapp"})
    # Combines with the other filters.
    assert calls(api, admin, channel="whatsapp", direction="unknown")["total"] == 1
    assert calls(api, admin, channel="whatsapp", search="Asha")["total"] == 1


def test_unknown_channel_filter_is_422(api, admin, mixed_calls):
    for path in ("/admin/calls", "/admin/calls/export"):
        assert api.get(path, headers=admin.headers, params={"channel": "sms"}).status_code == 422


def test_export_channel_and_contact_name(api, admin, mixed_calls):
    rows = rows_of(export(api, admin))
    assert [r[6:8] for r in rows[1:]] == [["whatsapp", ""], ["whatsapp", "Asha"], ["phone", "Ravi"]]
    assert rows[2][2] == "Asha (918943379345)"
    rows = rows_of(export(api, admin, channel="phone"))
    assert [r[6] for r in rows[1:]] == ["phone"]
    assert export(api, admin, channel="whatsapp", direction="missed").status_code == 204
