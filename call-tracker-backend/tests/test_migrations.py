"""Migration 0003 (calls.phone_normalized) upgrades, backfills and downgrades.

Runs against the shared test database: it steps back to 0002, inserts calls
the old way (no phone_normalized), and always returns to head afterwards.
"""
import os
import uuid

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from app.db.session import engine

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BEFORE = "0002_one_active_device_per_user"


@pytest.fixture
def alembic_cfg(clean_db):
    cfg = Config(os.path.join(BACKEND_DIR, "alembic.ini"))
    engine.dispose()  # no pooled connection may hold locks on calls
    try:
        yield cfg
    finally:
        engine.dispose()
        command.upgrade(cfg, "head")


def _columns():
    return {c["name"] for c in inspect(engine).get_columns("calls")}


def _indexes():
    return {i["name"] for i in inspect(engine).get_indexes("calls")}


def _insert_old_calls(numbers):
    """Calls inserted with SQL that knows nothing of phone_normalized."""
    user_id, device_id = str(uuid.uuid4()), str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO users (id, name, email, role, is_active) "
            "VALUES (:id, 'Old', :email, 'agent', true)"), {"id": user_id, "email": f"{user_id}@t.local"})
        conn.execute(text("INSERT INTO devices (id, user_id) VALUES (:id, :u)"),
                     {"id": device_id, "u": user_id})
        for i, n in enumerate(numbers):
            conn.execute(text(
                "INSERT INTO calls (id, device_id, user_id, client_call_id, phone_number, direction) "
                "VALUES (:id, :d, :u, :c, :n, 'outgoing')"),
                {"id": str(uuid.uuid4()), "d": device_id, "u": user_id, "c": str(i), "n": n})


def test_upgrade_backfills_and_downgrade_removes(alembic_cfg):
    command.downgrade(alembic_cfg, BEFORE)
    assert "phone_normalized" not in _columns()
    assert "ix_calls_phone_normalized" not in _indexes()

    _insert_old_calls(["09995817432", "+91 99958 17432", "9995817432", "12345", "abc", None,
                       "+1 650 253 0000"])
    command.upgrade(alembic_cfg, "head")

    assert "phone_normalized" in _columns()
    assert "ix_calls_phone_normalized" in _indexes()
    with engine.connect() as conn:
        rows = dict(conn.execute(text(
            "SELECT coalesce(phone_number, '<null>'), phone_normalized FROM calls")).all())
    assert rows == {
        "09995817432": "+919995817432",
        "+91 99958 17432": "+919995817432",
        "9995817432": "+919995817432",
        "12345": None,
        "abc": None,
        "<null>": None,
        "+1 650 253 0000": "+16502530000",
    }

    command.downgrade(alembic_cfg, BEFORE)
    assert "phone_normalized" not in _columns()
    assert "ix_calls_phone_normalized" not in _indexes()


def test_backfill_handles_more_than_one_chunk(alembic_cfg):
    command.downgrade(alembic_cfg, BEFORE)
    numbers = [f"98{i:08d}" for i in range(2500)]  # 2500 distinct valid mobiles
    _insert_old_calls(numbers)
    command.upgrade(alembic_cfg, "head")
    with engine.connect() as conn:
        missing = conn.execute(text(
            "SELECT count(*) FROM calls WHERE phone_normalized IS NULL")).scalar()
        sample = conn.execute(text(
            "SELECT phone_normalized FROM calls WHERE phone_number = '9800002499'")).scalar()
    assert missing == 0
    assert sample == "+919800002499"
