"""Unit tests for app.services.call_service, called directly with a DB session
(no HTTP). The API behaviour is pinned separately in test_calls_batch.py and
test_admin_calls.py."""
import ast
import csv
import io
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app import models
from app.db.session import SessionLocal
from app.services import call_service
from app.services.call_service import (
    DEVICE_NOT_FOUND, DEVICE_NOT_YOURS, EXPORT_CHUNK, EXPORT_HEADER, MAX_PAGE_SIZE,
    CallFilters, csv_safe, export_row,
)
from app.services.errors import Forbidden, NotFound, ValidationFailed
from conftest import add_call, add_device, ist

STARTED = datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc)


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


@pytest.fixture
def people(make_agent):
    """Two agents and five calls (IST). c1/c5 share a duration; c2/c3 share a
    timestamp, so both tie-breaks are exercised."""
    asha, binu = make_agent("Asha"), make_agent("Binu")
    ids = {
        "c1": add_call(asha, "outgoing", ist(2026, 1, 10, 9, 0), 125, "+919800000001",
                       "Ravi Kumar", status="uploaded"),
        "c2": add_call(asha, "incoming", ist(2026, 1, 11, 10, 30), 30, "+919800000002"),
        "c3": add_call(asha, "missed", ist(2026, 1, 11, 10, 30), 0, "+919800000003",
                       "50% Off_Shop"),
        "c4": add_call(binu, "outgoing", ist(2026, 1, 13, 12, 0), 600, "+919800000004",
                       '=HYPERLINK("x")', status="uploaded"),
        "c5": add_call(binu, "incoming", ist(2026, 1, 14, 23, 45), 125, "+919811111111",
                       "Meena"),
    }
    return SimpleNamespace(asha=asha, binu=binu, ids=ids, names={v: k for k, v in ids.items()})


def call(cid, direction="outgoing", duration=60, **kw):
    return {"client_call_id": cid, "direction": direction, "started_at": STARTED,
            "duration_sec": duration, **kw}


def stored(**filters):
    s = SessionLocal()
    try:
        q = s.query(models.Call)
        for k, v in filters.items():
            q = q.filter(getattr(models.Call, k) == v)
        return q.order_by(models.Call.client_call_id).all()
    finally:
        s.close()


def test_service_does_not_import_fastapi():
    tree = ast.parse(Path(call_service.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "fastapi" not in imported and "starlette" not in imported


# ---------- receive_batch ----------

def test_batch_stores_and_asks_for_recordings(db, make_agent):
    a = make_agent()
    result = call_service.receive_batch(db, a.id, a.device_id, [
        call("1", "outgoing", 90, contact_name="Ravi", phone_number="+911"),
        call("2", "incoming", 0),
        call("3", "Missed", 12),  # ring time, any case
    ])
    assert (result.received, result.need_recording) == (3, ["1"])
    assert [(r.client_call_id, r.user_id, r.device_id, r.duration_sec, r.recording_status)
            for r in stored(user_id=a.id)] == [
        ("1", a.id, a.device_id, 90, "pending"),
        ("2", a.id, a.device_id, 0, "not_needed"),
        ("3", a.id, a.device_id, 0, "not_needed"),
    ]


def test_batch_does_not_change_the_callers_dicts(db, make_agent):
    a = make_agent()
    calls = [call("m", "missed", 12)]
    call_service.receive_batch(db, a.id, a.device_id, calls)
    assert calls[0]["duration_sec"] == 12


def test_batch_duration_defaults_to_zero(db, make_agent):
    a = make_agent()
    c = call("x")
    del c["duration_sec"]
    assert call_service.receive_batch(db, a.id, a.device_id, [c]).need_recording == []
    assert stored(client_call_id="x")[0].recording_status == "not_needed"


def test_batch_resend_is_idempotent_and_keeps_first_version(db, make_agent):
    a = make_agent()
    first = call_service.receive_batch(db, a.id, a.device_id, [call("x", contact_name="First")])
    again = call_service.receive_batch(db, a.id, a.device_id, [
        call("x", "incoming", 99, contact_name="Second"),
    ])
    assert (first.received, first.need_recording) == (1, ["x"])
    assert (again.received, again.need_recording) == (1, ["x"])  # counts what was sent
    [row] = stored(client_call_id="x")
    assert (row.direction, row.duration_sec, row.contact_name) == ("outgoing", 60, "First")


def test_batch_duplicate_within_one_batch_stored_once(db, make_agent):
    a = make_agent()
    result = call_service.receive_batch(db, a.id, a.device_id, [call("d"), call("d")])
    assert (result.received, result.need_recording) == (2, ["d", "d"])
    assert len(stored(client_call_id="d")) == 1


def test_batch_same_client_id_on_two_devices_is_two_calls(db, make_agent):
    a, b = make_agent(), make_agent()
    call_service.receive_batch(db, a.id, a.device_id, [call("7")])
    call_service.receive_batch(db, b.id, b.device_id, [call("7")])
    assert len(stored(client_call_id="7")) == 2


def test_batch_need_recording_skips_uploaded(db, make_agent):
    a = make_agent()
    # Different numbers: two calls to one number at the same instant are one call.
    calls = [call("r1", phone_number="+919800000001"), call("r2", phone_number="+919800000002")]
    call_service.receive_batch(db, a.id, a.device_id, calls)
    db.query(models.Call).filter(models.Call.client_call_id == "r1").update(
        {models.Call.recording_status: "uploaded"})
    db.commit()
    result = call_service.receive_batch(db, a.id, a.device_id, calls)
    assert result.need_recording == ["r2"]


def test_batch_accepts_uuid_objects(db, make_agent):
    a = make_agent()
    result = call_service.receive_batch(db, uuid.UUID(a.id), uuid.UUID(a.device_id), [call("u")])
    assert result.received == 1
    assert stored(client_call_id="u")[0].user_id == a.id


@pytest.mark.parametrize("calls", [[call("cross")], []])
def test_batch_other_users_device_is_forbidden(db, make_agent, calls):
    a, b = make_agent(), make_agent()
    call_service.receive_batch(db, b.id, b.device_id, [call("cross")])
    with pytest.raises(Forbidden) as e:
        call_service.receive_batch(db, a.id, b.device_id, calls)
    assert e.value.message == DEVICE_NOT_YOURS
    [row] = stored(client_call_id="cross")
    assert row.user_id == b.id  # untouched
    assert stored(user_id=a.id) == []


@pytest.mark.parametrize("calls", [[call("u1")], []])
def test_batch_unknown_device_is_not_found(db, make_agent, calls):
    a = make_agent()
    with pytest.raises(NotFound) as e:
        call_service.receive_batch(db, a.id, str(uuid.uuid4()), calls)
    assert e.value.message == DEVICE_NOT_FOUND
    assert stored(user_id=a.id) == []


@pytest.mark.parametrize("device_id", ["not-a-uuid", "", " ", None, 1234])
def test_batch_malformed_device_id(db, make_agent, device_id):
    a = make_agent()
    with pytest.raises(ValidationFailed) as e:
        call_service.receive_batch(db, a.id, device_id, [call("u1")])
    assert e.value.message == "device_id must be a valid UUID"


# ---------- filter_calls ----------

def matching(db, people, **kwargs):
    q = call_service.filter_calls(db, **kwargs).order_by(models.Call.started_at, models.Call.id)
    return sorted(people.names[c.id] for c in q)


def test_filter_no_arguments_is_everything(db, people):
    assert matching(db, people) == ["c1", "c2", "c3", "c4", "c5"]


def test_filter_by_agent(db, people):
    assert matching(db, people, user_id=people.asha.id) == ["c1", "c2", "c3"]
    assert matching(db, people, user_id=uuid.UUID(people.binu.id)) == ["c4", "c5"]
    assert matching(db, people, user_id=str(uuid.uuid4())) == []


def test_filter_malformed_agent(db, people):
    with pytest.raises(ValidationFailed) as e:
        call_service.filter_calls(db, user_id="nope")
    assert e.value.message == "user_id must be a valid UUID"


def test_filter_direction_is_exact_value_any_case(db, people):
    assert matching(db, people, direction="missed") == ["c3"]
    assert matching(db, people, direction="Missed") == ["c3"]
    assert matching(db, people, direction="MISSED") == ["c3"]
    assert matching(db, people, direction="miss") == []
    assert matching(db, people, direction="rejected") == []  # separate from missed
    assert matching(db, people, direction=" missed ") == []  # not trimmed


def test_filter_direction_matches_stored_value_in_any_case(db, make_agent):
    a = make_agent()
    ids = {d: add_call(a, d) for d in ("MISSED", "Missed", "rejected", "Rejected")}
    got = {c.id for c in call_service.filter_calls(db, direction="missed")}
    assert got == {ids["MISSED"], ids["Missed"]}
    got = {c.id for c in call_service.filter_calls(db, direction="REJECTED")}
    assert got == {ids["rejected"], ids["Rejected"]}


@pytest.mark.parametrize("term,expected", [
    ("0000003", ["c3"]),
    ("ravi", ["c1"]),
    ("  meena  ", ["c5"]),
    ("%", ["c3"]),          # LIKE wildcards are literal
    ("_", ["c3"]),
    ("\\", []),
    ("   ", ["c1", "c2", "c3", "c4", "c5"]),
    ("", ["c1", "c2", "c3", "c4", "c5"]),
])
def test_filter_search(db, people, term, expected):
    assert matching(db, people, search=term) == expected


def test_filter_dates_naive_is_ist_and_inclusive(db, people):
    assert matching(db, people, start_date=datetime(2026, 1, 13, 12, 0)) == ["c4", "c5"]
    assert matching(db, people, end_date=datetime(2026, 1, 11, 10, 30)) == ["c1", "c2", "c3"]
    # 18:15 UTC == 23:45 IST
    assert matching(db, people, start_date=datetime(2026, 1, 14, 18, 15, tzinfo=timezone.utc)) == ["c5"]
    assert matching(db, people, start_date=datetime(2026, 1, 14, 18, 15, 1, tzinfo=timezone.utc)) == []


@pytest.mark.parametrize("kwargs,expected", [
    (dict(direction="outgoing", search="ravi"), ["c1"]),
    (dict(direction="outgoing", start_date=datetime(2026, 1, 11)), ["c4"]),
    (dict(search="+9198000", end_date=datetime(2026, 1, 12)), ["c1", "c2", "c3"]),
    (dict(start_date=datetime(2026, 1, 11), end_date=datetime(2026, 1, 13, 12, 0),
          direction="incoming"), ["c2"]),
    (dict(direction="incoming", search="meena", end_date=datetime(2026, 1, 14)), []),
])
def test_filter_combinations(db, people, kwargs, expected):
    assert matching(db, people, **kwargs) == expected


def test_filter_agent_combined_with_others(db, people):
    asha, binu = people.asha.id, people.binu.id
    assert matching(db, people, user_id=asha, direction="incoming", search="+91980000000") == ["c2"]
    assert matching(db, people, user_id=binu, direction="missed") == []
    assert matching(db, people, user_id=binu, start_date=datetime(2026, 1, 14)) == ["c5"]


def test_filter_start_after_end_is_empty(db, people):
    assert matching(db, people, start_date=datetime(2026, 1, 13), end_date=datetime(2026, 1, 12)) == []


def test_filter_calls_and_callfilters_agree(db, people):
    kw = dict(user_id=people.asha.id, search="+91")
    a = {c.id for c in call_service.filter_calls(db, **kw)}
    b = {c.id for c in CallFilters(**kw).apply(db.query(models.Call))}
    assert a == b and len(a) == 3
    assert call_service.count_calls(db, CallFilters(**kw)) == 3


# ---------- list_calls: sorting, tie-breaks, paging ----------

def page(db, people, filters=CallFilters(), **kw):
    rows, total = call_service.list_calls(db, filters, **kw)
    return [people.names[c.id] for c in rows], total


def test_list_default_newest_first_ties_by_id(db, people):
    names, total = page(db, people)
    assert total == 5
    c2_c3 = sorted(["c2", "c3"], key=lambda n: people.ids[n])  # same timestamp: by id
    assert names == ["c5", "c4", *c2_c3, "c1"]


def test_list_loads_agent(db, people):
    rows, _ = call_service.list_calls(db, CallFilters(user_id=people.binu.id))
    assert {c.user.name for c in rows} == {"Binu"}


@pytest.mark.parametrize("sort_by,sort_dir,expected", [
    ("started_at", "asc", ["c1", "*", "c4", "c5"]),
    ("started_at", None, ["c5", "c4", "*", "c1"]),
    # Equal durations (c1, c5): newest first, whichever way duration sorts.
    ("duration_sec", "asc", ["c3", "c2", "c5", "c1", "c4"]),
    ("duration_sec", "desc", ["c4", "c5", "c1", "c2", "c3"]),
    ("duration_sec", "ASC", ["c4", "c5", "c1", "c2", "c3"]),     # dir is case-sensitive
    ("phone_number", "asc", ["c1", "*", "c4", "c5"]),            # unknown column -> started_at
    (None, "asc", ["c1", "*", "c4", "c5"]),
])
def test_list_sorting(db, people, sort_by, sort_dir, expected):
    tie = sorted(["c2", "c3"], key=lambda n: people.ids[n])  # c2/c3: same time, id ascending
    expected = [x for n in expected for x in (tie if n == "*" else [n])]
    assert page(db, people, sort_by=sort_by, sort_dir=sort_dir)[0] == expected


def test_list_identical_timestamps_page_stably(db, make_agent):
    a = make_agent()
    at = ist(2026, 3, 1, 10, 0)
    ids = sorted(add_call(a, started_at=at, duration=10) for _ in range(4))
    for sort_by in (None, "duration_sec"):
        for sort_dir in ("asc", "desc"):
            got = [call_service.list_calls(db, CallFilters(), limit=1, offset=i,
                                           sort_by=sort_by, sort_dir=sort_dir)[0][0].id
                   for i in range(4)]
            assert got == ids


def test_list_paging_and_total(db, people):
    assert page(db, people, limit=2)[0][:2] == ["c5", "c4"]
    assert page(db, people, limit=2, offset=4) == (["c1"], 5)
    assert page(db, people, offset=10) == ([], 5)
    assert page(db, people, CallFilters(user_id=people.binu.id), limit=1) == (["c5"], 2)


@pytest.mark.parametrize("kw", [dict(limit=0), dict(limit=MAX_PAGE_SIZE + 1), dict(offset=-1)])
def test_list_paging_bounds(db, people, kw):
    with pytest.raises(ValidationFailed):
        call_service.list_calls(db, CallFilters(), **kw)


def test_list_max_page_size_allowed(db, people):
    assert page(db, people, limit=MAX_PAGE_SIZE)[1] == 5


# ---------- CSV ----------

def parse(chunks):
    text = "".join(chunks)
    assert not text.startswith("﻿")  # the BOM is the route's job
    return list(csv.reader(io.StringIO(text)))


def test_export_csv_rows_newest_first_and_escaped(db, people):
    tie = sorted(["c2", "c3"], key=lambda n: people.ids[n])
    rows = parse(call_service.export_csv(db, CallFilters()))
    assert rows[0] == EXPORT_HEADER
    by_name = {
        "c5": ["2026-01-14 23:45", "Binu", "Meena (+919811111111)", "incoming", "2:05", "No",
               "phone", "Meena", "incoming"],
        "c4": ["2026-01-13 12:00", "Binu", "'=HYPERLINK(\"x\") (+919800000004)", "outgoing",
               "10:00", "Yes", "phone", "'=HYPERLINK(\"x\")", "outgoing"],
        "c3": ["2026-01-11 10:30", "Asha", "50% Off_Shop (+919800000003)", "missed", "0:00", "No",
               "phone", "50% Off_Shop", "missed"],
        "c2": ["2026-01-11 10:30", "Asha", "Unknown (+919800000002)", "incoming", "0:30", "No",
               "phone", "", "incoming"],
        "c1": ["2026-01-10 09:00", "Asha", "Ravi Kumar (+919800000001)", "outgoing", "2:05", "Yes",
               "phone", "Ravi Kumar", "outgoing"],
    }
    assert rows[1:] == [by_name[n] for n in ["c5", "c4", *tie, "c1"]]


def test_export_csv_uses_filters(db, people):
    rows = parse(call_service.export_csv(db, CallFilters(user_id=people.binu.id, search="meena")))
    assert [r[2] for r in rows[1:]] == ["Meena (+919811111111)"]
    assert parse(call_service.export_csv(db, CallFilters(direction="nope"))) == [EXPORT_HEADER]


def test_export_csv_quotes_commas_quotes_and_newlines(db, make_agent):
    a = make_agent('Asha "A", Sales')
    add_call(a, contact_name='Line1\nLine2, "q"', number="+911", direction="outgoing")
    [row] = parse(call_service.export_csv(db, CallFilters()))[1:]
    assert row[1] == 'Asha "A", Sales'
    assert row[2] == 'Line1\nLine2, "q" (+911)'


@pytest.mark.parametrize("name,contact,direction", [
    ("@admin", "+cmd", "=1+1"),
    ("-x", "=SUM(A1)", "\tx"),
    ("+y", "@me", "\rx"),
])
def test_export_csv_escapes_every_cell(db, make_agent, name, contact, direction):
    a = make_agent(name)
    add_call(a, contact_name=contact, number=None, direction=direction)
    [row] = parse(call_service.export_csv(db, CallFilters()))[1:]
    assert row[1:4] == ["'" + name, "'" + contact, "'" + direction]


def test_export_csv_streams_in_chunks(db, make_agent):
    a = make_agent()
    n = EXPORT_CHUNK * 2 + 3
    db.execute(pg_insert(models.Call).values([{
        "device_id": a.device_id, "user_id": a.id, "client_call_id": f"bulk-{i}",
        "phone_number": f"+91{i:010d}", "direction": "outgoing",
        "started_at": ist(2026, 1, 1), "duration_sec": i, "recording_status": "pending",
    } for i in range(n)]))
    db.commit()
    chunks = list(call_service.export_csv(db, CallFilters()))
    assert len(chunks) == 3  # 500 + 500 + 3 (+ header in the first)
    rows = parse(chunks)
    assert len(rows) == 1 + n and len({r[2] for r in rows[1:]}) == n


def test_export_row_fallbacks():
    def row(agent=None, **kw):
        fields = dict(started_at=None, contact_name=None, phone_number=None,
                      duration_sec=None, direction=None, recording_status=None, channel=None)
        return export_row(SimpleNamespace(**{**fields, **kw}), agent)
    assert row() == ["", "", "Unknown", "", "0:00", "No", "phone", "", ""]
    assert row(channel="whatsapp", contact_name="=Asha")[6:8] == ["whatsapp", "'=Asha"]
    assert row(direction="outgoing", duration_sec=0)[8] == "unanswered"
    assert row(direction="outgoing", duration_sec=5)[8] == "outgoing"
    assert row(contact_name="Only Name")[2] == "Only Name"
    assert row(phone_number="+911")[2] == "Unknown (+911)"
    assert row(duration_sec=-5)[4] == "0:00"
    assert row(duration_sec=3661)[4] == "61:01"
    assert row(started_at=datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc))[0] == "2026-01-01 05:30"
    assert row(agent="Asha", recording_status="uploaded")[1::4] == ["Asha", "Yes"]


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


# ---------- receive_batch: need_recording follows the stored row ----------

def set_status(db, cid, status):
    db.query(models.Call).filter(models.Call.client_call_id == cid).update(
        {models.Call.recording_status: status})
    db.commit()


def test_resend_with_talk_time_moves_not_needed_to_pending(db, make_agent):
    a = make_agent()
    first = call_service.receive_batch(db, a.id, a.device_id, [
        call("x", "outgoing", 0, contact_name="First")])
    assert first.need_recording == []
    again = call_service.receive_batch(db, a.id, a.device_id, [
        call("x", "outgoing", 75, contact_name="Second")])
    assert again.need_recording == ["x"]
    [row] = stored(client_call_id="x")
    assert (row.duration_sec, row.recording_status, row.contact_name) == (75, "pending", "First")


def test_talk_time_upgrade_only_touches_this_device(db, make_agent):
    a, b = make_agent(), make_agent()
    call_service.receive_batch(db, a.id, a.device_id, [call("x", duration=0)])
    call_service.receive_batch(db, b.id, b.device_id, [call("x", duration=0)])
    call_service.receive_batch(db, a.id, a.device_id, [call("x", duration=40)])
    assert {(r.device_id, r.recording_status) for r in stored(client_call_id="x")} == {
        (a.device_id, "pending"), (b.device_id, "not_needed")}


def test_stored_missed_call_never_gains_talk_time(db, make_agent):
    a = make_agent()
    call_service.receive_batch(db, a.id, a.device_id, [call("m", "Missed", 0)])
    again = call_service.receive_batch(db, a.id, a.device_id, [call("m", "incoming", 60)])
    assert again.need_recording == []
    [row] = stored(client_call_id="m")
    assert (row.direction, row.duration_sec, row.recording_status) == ("Missed", 0, "not_needed")


def test_resend_never_lowers_a_pending_call(db, make_agent):
    a = make_agent()
    call_service.receive_batch(db, a.id, a.device_id, [call("p", duration=50)])
    # Stored row still wants its recording, whatever the resend says.
    again = call_service.receive_batch(db, a.id, a.device_id, [call("p", duration=0)])
    assert again.need_recording == ["p"]
    [row] = stored(client_call_id="p")
    assert (row.duration_sec, row.recording_status) == (50, "pending")


@pytest.mark.parametrize("status,wanted", [
    ("pending", True), ("not_found", True), ("uploaded", False), ("not_needed", False),
    ("too_large", False),  # refused as over the size limit: never asked for again
])
def test_need_recording_follows_stored_status(db, make_agent, status, wanted):
    a = make_agent()
    call_service.receive_batch(db, a.id, a.device_id, [call("s", "missed" if status == "not_needed" else "outgoing")])
    set_status(db, "s", status)
    again = call_service.receive_batch(db, a.id, a.device_id, [call("s", "outgoing", 30)])
    assert again.need_recording == (["s"] if wanted else [])


def test_same_call_twice_in_one_batch_zero_then_talk_time(db, make_agent):
    a = make_agent()
    result = call_service.receive_batch(db, a.id, a.device_id, [
        call("d", duration=0), call("d", duration=20), call("d", duration=10)])
    assert result.need_recording == ["d", "d", "d"]
    [row] = stored(client_call_id="d")
    assert (row.duration_sec, row.recording_status) == (20, "pending")


# ---------- receive_batch: size cap ----------

def test_batch_at_the_cap_is_stored(db, make_agent):
    a = make_agent()
    n = call_service.MAX_BATCH_CALLS
    calls = [call(str(i), started_at=STARTED + timedelta(minutes=i)) for i in range(n)]
    result = call_service.receive_batch(db, a.id, a.device_id, calls)
    assert result.received == n
    assert len(stored(device_id=a.device_id)) == n


def test_batch_over_the_cap_is_rejected_before_anything_is_stored(db, make_agent):
    a = make_agent()
    calls = [call(str(i)) for i in range(call_service.MAX_BATCH_CALLS + 1)]
    with pytest.raises(ValidationFailed) as e:
        call_service.receive_batch(db, a.id, a.device_id, calls)
    assert e.value.message == call_service.BATCH_TOO_LARGE
    assert stored(device_id=a.device_id) == []
