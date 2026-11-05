"""Unit tests for app.services.health_service, called directly with a DB session
(no HTTP), on the known dataset from test_stats.py. Time is pinned with `now`,
so every number is exact. The API behaviour (and the badge thresholds, by
parametrised case) is pinned in test_stats.py."""
import ast
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import models
from app.core.constants import IST
from app.db.session import SessionLocal
from app.services import health_service
from app.services.health_service import AgentHealth, agent_health, health_report
from conftest import add_call, add_device

NOW = datetime(2026, 3, 15, 12, 0, tzinfo=IST)
OLD = NOW - timedelta(hours=2)  # received long enough ago to count as missing


@pytest.fixture
def db(clean_db):
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def make_agent(make_user):
    """An agent with a bare device row; no pairing, no HTTP."""
    def make(name=None, **kw):
        a = make_user(role="agent", name=name, **kw)
        a.device_id = add_device(a.id)
        return a
    return make


def set_heartbeat(device_id, when):
    db = SessionLocal()
    db.query(models.Device).filter(models.Device.id == device_id).update(
        {models.Device.last_synced_at: when})
    db.commit()
    db.close()


def test_service_does_not_import_fastapi():
    tree = ast.parse(Path(health_service.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "fastapi" not in imported and "starlette" not in imported


@pytest.fixture
def people(make_agent, make_user):
    """The /admin/health dataset from test_stats.py, relative to NOW."""
    # Asha: 4 answered (3 uploaded), 1 still uploading, plus calls that never count.
    asha = make_agent("Asha")
    add_call(asha, "outgoing", NOW - timedelta(hours=20), 60, status="uploaded", created_at=OLD)
    add_call(asha, "incoming", NOW - timedelta(days=2), 60, status="uploaded", created_at=OLD)
    add_call(asha, "Outgoing", NOW - timedelta(days=3), 60, status="uploaded", created_at=OLD)
    add_call(asha, "incoming", NOW - timedelta(days=4), 45, status="pending", created_at=OLD)
    add_call(asha, "incoming", NOW - timedelta(minutes=15), 30, status="pending",
             created_at=NOW - timedelta(minutes=10))
    add_call(asha, "missed", NOW - timedelta(days=1), 0, created_at=OLD)
    add_call(asha, "outgoing", NOW - timedelta(days=1), 0, created_at=OLD)  # unanswered
    add_call(asha, "incoming", NOW - timedelta(days=10), 100, created_at=OLD)  # outside 7 days
    set_heartbeat(asha.device_id, NOW - timedelta(hours=30))

    # Binu: all 5 recorded, nothing heard from the phone for 80h (no heartbeat).
    binu = make_agent("Binu")
    for i in range(5):
        add_call(binu, "outgoing", NOW - timedelta(days=4, minutes=i), 60,
                 status="uploaded", created_at=NOW - timedelta(hours=80))

    chitra = make_user(role="agent", name="Chitra")  # never set up a phone

    dev = make_agent("Dev", is_active=False)  # disabled: never listed
    add_call(dev, created_at=OLD)

    # Esha: exactly 80% coverage, recent heartbeat.
    esha = make_agent("Esha")
    for status in ("uploaded",) * 4 + ("not_found",):
        add_call(esha, "incoming", NOW - timedelta(days=1), 10, status=status, created_at=OLD)
    set_heartbeat(esha.device_id, NOW - timedelta(hours=1))

    # Farid: answered calls, no recordings; heartbeat exactly 24h ago.
    farid = make_agent("Farid")
    for _ in range(2):
        add_call(farid, "outgoing", NOW - timedelta(days=1), 10, status="pending", created_at=OLD)
    set_heartbeat(farid.device_id, NOW - timedelta(hours=24))

    return SimpleNamespace(asha=asha, binu=binu, chitra=chitra, dev=dev, esha=esha, farid=farid)


def test_health_known_dataset(db, people):
    p = people
    r = health_report(db, 7, now=NOW)
    assert r.generated_at == NOW and r.generated_at.utcoffset() == timedelta(hours=5, minutes=30)
    assert r.agents == [
        AgentHealth(p.asha.id, "Asha", answered_calls=4, recordings=3, missing=1, uploading=1,
                    coverage=0.75, recording_badge="low",
                    last_synced_at=NOW - timedelta(hours=30),
                    last_call_at=NOW - timedelta(minutes=15), sync_badge="stale"),
        AgentHealth(p.binu.id, "Binu", answered_calls=5, recordings=5, missing=0, uploading=0,
                    coverage=1.0, recording_badge="good",
                    last_synced_at=NOW - timedelta(hours=80),
                    last_call_at=NOW - timedelta(days=4), sync_badge="critical"),
        AgentHealth(p.chitra.id, "Chitra", answered_calls=0, recordings=0, missing=0, uploading=0,
                    coverage=None, recording_badge="no_calls", last_synced_at=None,
                    last_call_at=None, sync_badge="no_data"),
        AgentHealth(p.esha.id, "Esha", answered_calls=5, recordings=4, missing=1, uploading=0,
                    coverage=0.8, recording_badge="good",
                    last_synced_at=NOW - timedelta(hours=1),
                    last_call_at=NOW - timedelta(days=1), sync_badge="active"),
        AgentHealth(p.farid.id, "Farid", answered_calls=2, recordings=0, missing=2, uploading=0,
                    coverage=0.0, recording_badge="none",
                    last_synced_at=NOW - timedelta(hours=24),
                    last_call_at=NOW - timedelta(days=1), sync_badge="stale"),
    ]
    # Times come back in India time.
    assert all(a.last_synced_at.utcoffset() == timedelta(hours=5, minutes=30)
               for a in r.agents if a.last_synced_at)


def test_health_narrower_window_keeps_sync_state(db, people):
    binu = {a.name: a for a in health_report(db, 3, now=NOW).agents}["Binu"]
    assert (binu.answered_calls, binu.coverage, binu.recording_badge, binu.sync_badge) == (
        0, None, "no_calls", "critical")


def test_health_date_range(db, people):
    # [NOW-3.5d, NOW-1d): Asha's 2-day and 3-day calls, both uploaded. The 20h-old
    # call and the uploading one are after `until`; sync state is still as of NOW.
    r = agent_health(db, since=NOW - timedelta(days=3, hours=12),
                     until=NOW - timedelta(days=1), agent_id=uuid.UUID(people.asha.id), now=NOW)
    [a] = r.agents
    assert (a.answered_calls, a.recordings, a.missing, a.uploading, a.coverage,
            a.recording_badge, a.sync_badge) == (2, 2, 0, 0, 1.0, "good", "stale")


def test_health_one_agent(db, people):
    [e] = agent_health(db, since=NOW - timedelta(days=7), agent_id=uuid.UUID(people.esha.id),
                       now=NOW).agents
    assert (e.name, e.coverage, e.recording_badge) == ("Esha", 0.8, "good")
    # A disabled agent or an unknown id: nothing.
    assert agent_health(db, since=NOW - timedelta(days=7), agent_id=uuid.UUID(people.dev.id),
                        now=NOW).agents == []
    assert agent_health(db, since=NOW - timedelta(days=7), agent_id=uuid.uuid4(),
                        now=NOW).agents == []


def test_health_ist_day_boundary(db, make_agent):
    """A naive `since` is India time: midnight IST is 18:30 UTC the day before."""
    a = make_agent("Asha")
    add_call(a, "outgoing", datetime(2026, 3, 9, 23, 59, tzinfo=IST), 10,
             status="uploaded", created_at=OLD)
    add_call(a, "outgoing", datetime(2026, 3, 10, 0, 0, tzinfo=IST), 10,
             status="uploaded", created_at=OLD)
    add_call(a, "outgoing", datetime(2026, 3, 10, 23, 59, tzinfo=IST), 10,
             status="pending", created_at=OLD)
    add_call(a, "outgoing", datetime(2026, 3, 11, 0, 0, tzinfo=IST), 10,
             status="uploaded", created_at=OLD)
    [h] = agent_health(db, since=datetime(2026, 3, 10), until=datetime(2026, 3, 11), now=NOW).agents
    assert (h.answered_calls, h.recordings, h.missing, h.coverage) == (2, 1, 1, 0.5)


def test_health_uploading_grace_is_relative_to_now(db, make_agent):
    a = make_agent("Asha")
    add_call(a, "incoming", NOW - timedelta(hours=3), 30, status="pending",
             created_at=NOW - timedelta(minutes=59))
    [h] = health_report(db, now=NOW).agents
    assert (h.answered_calls, h.uploading, h.recording_badge) == (0, 1, "no_calls")
    # Two hours later the same call is missing.
    [h] = health_report(db, now=NOW + timedelta(hours=2)).agents
    assert (h.answered_calls, h.missing, h.uploading, h.recording_badge) == (1, 1, 0, "none")


def test_health_empty(db):
    r = health_report(db, now=NOW)
    assert (r.generated_at, r.agents) == (NOW, [])


def test_health_ignores_future_calls(db, make_agent):
    a = make_agent("Asha")
    add_call(a, "outgoing", NOW - timedelta(days=1), 60, status="uploaded", created_at=OLD)
    add_call(a, "outgoing", NOW + timedelta(hours=5), 60, status="pending", created_at=OLD)
    add_call(a, "incoming", NOW + timedelta(days=30), 60, status="uploaded", created_at=OLD)
    [h] = health_report(db, now=NOW).agents
    assert (h.answered_calls, h.recordings, h.missing, h.coverage) == (1, 1, 0, 1.0)
    assert h.last_call_at == NOW - timedelta(days=1)
    # An explicit until past now stops at now too.
    [h] = agent_health(db, since=NOW - timedelta(days=7), until=NOW + timedelta(days=60),
                       now=NOW).agents
    assert (h.answered_calls, h.last_call_at) == (1, NOW - timedelta(days=1))


def test_too_large_counts_like_not_found(db, make_agent):
    # A call refused as too large is a missing recording, never "uploading",
    # even when it was received a moment ago.
    found = {}
    for status in ("not_found", "too_large"):
        a = make_agent(status)
        add_call(a, "incoming", NOW - timedelta(days=1), 10, status="uploaded", created_at=OLD)
        add_call(a, "outgoing", NOW - timedelta(days=1), 10, status=status, created_at=OLD)
        add_call(a, "outgoing", NOW - timedelta(minutes=5), 10, status=status,
                 created_at=NOW - timedelta(minutes=1))
        [h] = agent_health(db, since=NOW - timedelta(days=7), agent_id=a.id, now=NOW).agents
        found[status] = h
    nf, tl = found["not_found"], found["too_large"]
    assert (tl.answered_calls, tl.recordings, tl.missing, tl.uploading, tl.coverage, tl.recording_badge) \
        == (nf.answered_calls, nf.recordings, nf.missing, nf.uploading, nf.coverage, nf.recording_badge) \
        == (3, 1, 2, 0, 0.3333, "low")


def test_health_last_sync_comes_from_the_active_device_only(db, make_agent):
    a = make_agent("Asha")  # its device is the active one
    # The replaced phone: recent heartbeat and a recent call, both ignored for "last sync".
    old_device = add_device(a.id, deactivated_at=NOW - timedelta(minutes=30))
    set_heartbeat(old_device, NOW - timedelta(minutes=40))
    add_call(a, "outgoing", NOW - timedelta(hours=2), 60, status="uploaded",
             created_at=NOW - timedelta(hours=1), device_id=old_device)

    def health():
        [h] = agent_health(db, since=NOW - timedelta(days=7), agent_id=uuid.UUID(a.id), now=NOW).agents
        return h

    h = health()
    assert (h.last_synced_at, h.sync_badge) == (None, "no_data")
    assert (h.answered_calls, h.recordings) == (1, 1)  # the old phone's calls still count

    # The new phone's first call stands in until it sends a heartbeat...
    add_call(a, "outgoing", NOW - timedelta(hours=6), 60, created_at=NOW - timedelta(hours=5))
    assert health().last_synced_at == NOW - timedelta(hours=5)
    # ...which then wins.
    set_heartbeat(a.device_id, NOW - timedelta(hours=3))
    assert health().last_synced_at == NOW - timedelta(hours=3)
