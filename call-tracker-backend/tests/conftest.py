"""Test setup: point the app at a throwaway Postgres database before it's imported.

The backend uses Postgres-only features (ON CONFLICT, FILTER, timezone()), so the
tests need a real Postgres. They use ONLY the database named by TEST_DATABASE_URL
(dropped and recreated on every run), which must be on a local host. .env is never read here: it
holds the production DATABASE_URL, and the tests must never reach that server.

With docker compose running:
    TEST_DATABASE_URL=postgresql+psycopg2://dialync:dialync@localhost:5433/call_tracker_test
"""
import os
import sys

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

# Hosts a test database may live on: this machine, or the compose `db` service.
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "db", "host.docker.internal"}

_test_url = os.getenv("TEST_DATABASE_URL")
if not _test_url:
    pytest.exit(
        "TEST_DATABASE_URL is not set. Point it at a local Postgres, e.g. "
        "postgresql+psycopg2://dialync:dialync@localhost:5433/call_tracker_test",
        returncode=2,
    )

_target = make_url(_test_url)
if _target.host not in LOCAL_HOSTS:
    pytest.exit(
        f"Refusing to run tests against non-local host {_target.host!r}. "
        "TEST_DATABASE_URL must point at a local Postgres.",
        returncode=2,
    )
if not (_target.database or "").endswith("_test"):
    pytest.exit(
        f"Refusing to use database {_target.database!r}: the test database name "
        "must end in '_test' so a real database is never used by mistake.",
        returncode=2,
    )

# Start from an empty test database every run, so the schema below is built
# purely by the Alembic migrations (and the migrations themselves get tested).
_admin = create_engine(_target.set(database="postgres"), isolation_level="AUTOCOMMIT")
with _admin.connect() as conn:
    conn.execute(text(f'DROP DATABASE IF EXISTS "{_target.database}" WITH (FORCE)'))
    conn.execute(text(f'CREATE DATABASE "{_target.database}"'))
_admin.dispose()

# Env vars win over .env in pydantic-settings, so the app now uses the test DB.
# Set unconditionally so a prod value in the shell or .env can never leak in.
os.environ["DATABASE_URL"] = _test_url
os.environ["SECRET_KEY"] = "test-secret-key"

# Build the schema exactly as production gets it: alembic upgrade head.
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

command.upgrade(Config(os.path.join(BACKEND_DIR, "alembic.ini")), "head")
