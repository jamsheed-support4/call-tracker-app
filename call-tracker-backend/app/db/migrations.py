"""UNUSED — kept for reference only. Nothing imports or calls these functions.

These idempotent fixes used to run on every boot, next to create_all. The schema
is now managed by Alembic (see alembic/versions/0001_baseline.py, which already
includes their schema changes). Delete this file once production is on Alembic.
"""
from app import models
from app.db.session import SessionLocal, engine
from app.services import connect_code


def _migrate_connect_codes() -> None:
    """Bring an existing database up to the connect-code schema, idempotently.

    create_all() only creates missing TABLES, so a live users table needs the new
    column added by hand. Every statement is IF-NOT-EXISTS/no-op safe, so this is
    harmless on a fresh database and on every subsequent boot.
    """
    with engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE users ADD COLUMN IF NOT EXISTS connect_code VARCHAR")
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_connect_code ON users (connect_code)"
        )
        # Agents onboarded by code have no password at all.
        conn.exec_driver_sql("ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL")

    # Backfill: no existing agent may be left without a code.
    db = SessionLocal()
    try:
        pending = (
            db.query(models.User)
            .filter(models.User.role == "agent", models.User.connect_code.is_(None))
            .all()
        )
        for agent in pending:
            agent.connect_code = connect_code.unique_code(db)
            db.flush()  # claim the code now, so the next loop sees it as taken
        if pending:
            db.commit()
    finally:
        db.close()


def _migrate_device_binding() -> None:
    """Add the device-binding columns to an existing database, idempotently.

    Same reasoning as _migrate_connect_codes: create_all() never alters a table
    that already exists. Nothing is backfilled on purpose — a NULL
    current_device_id / session_token simply means "not device-bound yet", and
    every token issued before this change carries no device claims, so those
    sessions keep working until the phone re-pairs.
    """
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS current_device_id UUID"
        )
        conn.exec_driver_sql(
            "ALTER TABLE devices ADD COLUMN IF NOT EXISTS session_token VARCHAR"
        )


def _migrate_unanswered_calls() -> None:
    """Fix rows synced before missed/rejected/blocked calls were normalised.

    Sets their duration to 0 and marks them "not_needed", exactly as /calls/batch
    now does on insert. A recording already uploaded for one is left alone (its
    status stays "uploaded") so no audio becomes unreachable. Only touches rows
    that still need fixing, so it's a no-op on every boot after the first.
    """
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            UPDATE calls
            SET duration_sec = 0,
                recording_status = CASE
                    WHEN recording_status = 'uploaded' THEN 'uploaded'
                    ELSE 'not_needed'
                END
            WHERE lower(trim(direction)) IN ('missed', 'rejected', 'blocked')
              AND (
                  duration_sec IS DISTINCT FROM 0
                  OR recording_status IS DISTINCT FROM 'not_needed'
                     AND recording_status IS DISTINCT FROM 'uploaded'
              )
            """
        )
