"""Missed/rejected/blocked calls: never expect a recording, never count toward coverage.

Some phones store ring time as the duration of a missed call. Those calls must be
stored with duration 0, stay out of /recordings/pending, and stay out of the
Agent Health recording % denominator.
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import main
from app import models
from app.api.deps import get_current_user, require_admin
from app.db.migrations import _migrate_unanswered_calls
from app.db.session import SessionLocal


@pytest.fixture
def agent():
    db = SessionLocal()
    user = models.User(
        name=f"Test Agent {uuid.uuid4().hex[:6]}",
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

    yield ids

    db = SessionLocal()
    db.query(models.Call).filter(models.Call.user_id == ids[0]).delete()
    db.query(models.Device).filter(models.Device.id == ids[1]).delete()
    db.query(models.User).filter(models.User.id == ids[0]).delete()
    db.commit()
    db.close()


@pytest.fixture
def client(agent):
    user_id, _ = agent

    def as_agent():
        db = SessionLocal()
        try:
            return db.get(models.User, user_id)
        finally:
            db.close()

    main.app.dependency_overrides[get_current_user] = as_agent
    main.app.dependency_overrides[require_admin] = lambda: None
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def _call(cid, direction, duration):
    return {
        "client_call_id": cid,
        "phone_number": "+919800000000",
        "direction": direction,
        "started_at": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
        "duration_sec": duration,
    }


def _stored(device_id, cid):
    db = SessionLocal()
    try:
        return (
            db.query(models.Call)
            .filter(models.Call.device_id == device_id, models.Call.client_call_id == cid)
            .one()
        )
    finally:
        db.close()


def test_missed_call_with_ring_time_is_not_a_recording_gap(client, agent):
    user_id, device_id = agent
    res = client.post("/calls/batch", json={
        "device_id": device_id,
        "user_id": user_id,
        "calls": [
            _call("missed-1", "missed", 16),
            _call("answered-1", "incoming", 30),  # control: answered, needs audio
        ],
    })
    assert res.status_code == 200
    assert res.json()["need_recording"] == ["answered-1"]

    # Stored as 0 seconds, no recording expected.
    missed = _stored(device_id, "missed-1")
    assert missed.duration_sec == 0
    assert missed.recording_status == "not_needed"

    # Not in the app's retry list.
    pending = [p["client_call_id"] for p in client.get("/recordings/pending").json()]
    assert "missed-1" not in pending
    assert "answered-1" in pending

    # Not counted in recording %: only the answered call is in the denominator.
    # (Backdate the answered call past the upload grace period so it counts.)
    db = SessionLocal()
    db.query(models.Call).filter(models.Call.user_id == user_id).update(
        {models.Call.created_at: datetime.now(timezone.utc) - timedelta(hours=2)}
    )
    db.commit()
    db.close()
    health = client.get("/admin/health").json()
    me = next(a for a in health["agents"] if a["user_id"] == user_id)
    assert me["answered_calls"] == 1
    assert me["missing"] == 1


@pytest.mark.parametrize("direction", ["missed", "rejected", "blocked", "Missed"])
def test_migration_fixes_existing_rows_and_is_repeatable(agent, direction):
    user_id, device_id = agent
    db = SessionLocal()
    db.add(models.Call(
        device_id=device_id,
        user_id=user_id,
        client_call_id="legacy-1",
        direction=direction,
        started_at=datetime.now(timezone.utc),
        duration_sec=16,
        recording_status="pending",
    ))
    db.commit()
    db.close()

    # No longer run at startup (Alembic owns the schema); kept in app/db/migrations.py
    # for reference until production is on Alembic.
    _migrate_unanswered_calls()
    _migrate_unanswered_calls()  # safe to run again

    row = _stored(device_id, "legacy-1")
    assert row.duration_sec == 0
    assert row.recording_status == "not_needed"
