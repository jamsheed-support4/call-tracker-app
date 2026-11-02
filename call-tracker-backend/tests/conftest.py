"""Test setup: point the app at a throwaway Postgres database before it's imported.

The backend uses Postgres-only features (ON CONFLICT, FILTER, timezone()), so the
tests need a real Postgres. By default they use a `call_tracker_test` database on
the same server as DATABASE_URL (created if missing); set TEST_DATABASE_URL to use
another. The dev database itself is never touched.
"""
import os
import sys

from dotenv import dotenv_values
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

_env = dotenv_values(os.path.join(BACKEND_DIR, ".env"))
_base_url = os.getenv("DATABASE_URL") or _env.get("DATABASE_URL")
_test_url = os.getenv("TEST_DATABASE_URL") or (
    make_url(_base_url).set(database="call_tracker_test").render_as_string(hide_password=False)
)

# Create the test database if it doesn't exist yet.
_target = make_url(_test_url)
_admin = create_engine(_target.set(database="postgres"), isolation_level="AUTOCOMMIT")
with _admin.connect() as conn:
    exists = conn.execute(
        text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": _target.database}
    ).scalar()
    if not exists:
        conn.execute(text(f'CREATE DATABASE "{_target.database}"'))
_admin.dispose()

# Env vars win over .env in pydantic-settings, so the app now uses the test DB.
os.environ["DATABASE_URL"] = _test_url
os.environ.setdefault("SECRET_KEY", "test-secret-key")
