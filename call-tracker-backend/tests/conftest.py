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

# Set before anything from app/ is imported: env vars win over .env, so the
# app's settings can only ever see the test database.
os.environ["DATABASE_URL"] = _test_url
os.environ["SECRET_KEY"] = "test-secret-key"
# Tests drive the status check themselves (never the in-process scheduler).
os.environ["STATUS_CHECK_ENABLED"] = "false"
os.environ["INTERNAL_JOB_TOKEN"] = "test-job-token"
for _name in ("OFFICE_HOURS", "TIMEZONE", "OFFLINE_AFTER_MINUTES", "LATEST_APP_VERSION"):
    os.environ.pop(_name, None)  # the defaults, whatever the shell has

from app.core.config import normalize_database_url  # noqa: E402

# Same driver normalisation the app applies (postgres:// -> postgresql+psycopg2://).
_test_url = normalize_database_url(_test_url)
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

# Build the schema exactly as production gets it: alembic upgrade head.
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

command.upgrade(Config(os.path.join(BACKEND_DIR, "alembic.ini")), "head")


# ---------------------------------------------------------------------------
# Shared fixtures for the API tests.
#
# These go through the real auth (real JWTs, no dependency overrides), so they
# pin the behaviour of get_current_user / require_admin too. Imported here,
# after the env vars above are set, so the app binds to the test database.
# ---------------------------------------------------------------------------
import io  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app import main as app_main  # noqa: E402
from app import models  # noqa: E402
from app.core import rate_limit  # noqa: E402
from app.core.constants import needs_recording  # noqa: E402
from app.core.constants import IST  # noqa: E402
from app.core.phone import normalize_phone  # noqa: E402
from app.core.security import create_token, hash_password  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.services import connect_code as connect_code_service  # noqa: E402
from app import storage  # noqa: E402
from app.storage import FileNotFound, StorageBackend, StoredFile, StoredStream  # noqa: E402

PASSWORD = "correct-horse-1"


def _wipe_db():
    with engine.begin() as conn:
        conn.execute(text(
            "TRUNCATE alerts, agent_offline_episodes, agent_status_checks, "
            "recordings, calls, devices, users CASCADE"))


def _reset_rate_limit():
    for limiter in rate_limit.ALL:
        limiter.clear()


@pytest.fixture
def clean_db():
    """Empty tables and a fresh login throttle before (and after) the test,
    so aggregate endpoints see only the test's own data."""
    _wipe_db()
    _reset_rate_limit()
    yield
    _wipe_db()
    _reset_rate_limit()


class FakeStorage(StorageBackend):
    """In-memory storage backend."""

    def __init__(self):
        self.files: dict[str, tuple[bytes, str]] = {}  # key -> (data, content_type)
        self.opened: list[io.BytesIO] = []  # bodies handed out by open()

    def put(self, key, fileobj, content_type):
        self.files[key] = (fileobj.read(), content_type)

    def get(self, key):
        if key not in self.files:
            raise FileNotFound(key)  # what the real backends raise for a missing file
        return StoredFile(*self.files[key])

    def open(self, key):
        if key not in self.files:
            raise FileNotFound(key)
        data, content_type = self.files[key]
        body = io.BytesIO(data)
        self.opened.append(body)  # tests check these get closed
        return StoredStream(body, len(data), content_type)

    def delete(self, key):
        self.files.pop(key, None)

    def exists(self, key):
        return key in self.files


@pytest.fixture(autouse=True)
def frozen_clock():
    """app.core.clock, frozen per test: frozen_clock(datetime) sets "now" for
    office hours, status, the status check and alerts. Unfrozen = real time."""
    from app.core import clock

    def freeze(at):
        clock.freeze(at)
        return at

    yield freeze
    clock.unfreeze()


@pytest.fixture
def office_settings(monkeypatch):
    """office_settings(**overrides) swaps config.office_settings for one test,
    e.g. office_settings(offline_after_minutes=15)."""
    from app.core import config

    def apply(**overrides):
        settings = config.OfficeSettings(**overrides)
        monkeypatch.setattr(config, "office_settings", settings)
        return settings

    return apply


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch):
    """Every test gets a fake storage backend: no test can ever reach real storage."""
    fake = FakeStorage()
    monkeypatch.setattr(storage, "get_storage", lambda: fake)
    return fake


@pytest.fixture
def api(clean_db):
    app_main.app.dependency_overrides.clear()
    return TestClient(app_main.app)


@pytest.fixture(scope="session")
def password_hash():
    return hash_password(PASSWORD)  # bcrypt is slow: hash once per run


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def legacy_agent_token(user_id):
    """The non-expiring, not-device-bound token agent password login used to
    issue. Agents can no longer log in with a password, but such tokens may
    still be on phones."""
    return create_token(user_id=user_id, role="agent", expires_in=None)


@pytest.fixture
def make_user(clean_db, password_hash):
    """Insert a user directly. Agents get a connect code, admins don't."""

    def make(role="agent", name=None, email=None, with_password=True, is_active=True):
        tag = uuid.uuid4().hex[:8]
        db = SessionLocal()
        try:
            user = models.User(
                name=name or f"{role.title()} {tag}",
                email=email or f"{role}-{tag}@test.local",
                password_hash=password_hash if with_password else None,
                role=role,
                is_active=is_active,
                connect_code=connect_code_service.unique_code(db) if role == "agent" else None,
            )
            db.add(user)
            db.commit()
            return SimpleNamespace(
                id=user.id, name=user.name, email=user.email, role=role,
                connect_code=user.connect_code,
                password=PASSWORD if with_password else None,
            )
        finally:
            db.close()

    return make


@pytest.fixture
def admin(make_user):
    """An admin with a token exactly like /auth/login issues (12h expiry)."""
    a = make_user(role="admin", name="Admin", email="admin@test.local")
    a.token = create_token(user_id=a.id, role="admin")
    a.headers = bearer(a.token)
    return a


@pytest.fixture
def admin_headers(admin):
    return admin.headers


@pytest.fixture
def new_agent(api, make_user):
    """Create an agent and pair a phone with their connect code (the real
    onboarding flow). Returns ids, connect code and the device-bound token."""

    def make(name=None, **kw):
        a = make_user(role="agent", name=name, **kw)
        res = api.post("/devices/connect", json={
            "connect_code": a.connect_code,
            "device": {"brand": "samsung", "model": "SM-A15", "android_version": "14"},
        })
        assert res.status_code == 200, res.text
        body = res.json()
        a.token = body["access_token"]
        a.headers = bearer(a.token)
        a.device_id = body["device_id"]
        return a

    return make


@pytest.fixture
def agent(new_agent):
    return new_agent(name="Asha")


@pytest.fixture
def agent_headers(agent):
    return agent.headers


def set_active(user_id, active):
    db = SessionLocal()
    db.query(models.User).filter(models.User.id == user_id).update({models.User.is_active: active})
    db.commit()
    db.close()


def add_device(user_id, **fields):
    """A bare device row (no pairing session), for users made with make_user."""
    db = SessionLocal()
    d = models.Device(user_id=user_id, **fields)
    db.add(d)
    db.commit()
    device_id = d.id
    db.close()
    return device_id


def add_call(agent, direction="outgoing", started_at=None, duration=60,
             number="+919800000001", contact_name=None, status=None,
             created_at=None, client_call_id=None, device_id=None, user_id=None,
             phone_normalized=..., channel="phone", client_key=None, source=None,
             is_group=None):
    """Insert a call directly (status and phone_normalized default to what
    /calls/batch would set)."""
    db = SessionLocal()
    call = models.Call(
        device_id=device_id or agent.device_id,
        user_id=user_id or agent.id,
        client_call_id=client_call_id or (f"wa:{client_key}" if client_key else uuid.uuid4().hex),
        channel=channel,
        client_key=client_key,
        source=source,
        is_group=is_group,
        phone_number=number,
        phone_normalized=normalize_phone(number) if phone_normalized is ... else phone_normalized,
        contact_name=contact_name,
        direction=direction,
        started_at=started_at or datetime.now(timezone.utc) - timedelta(hours=2),
        duration_sec=duration,
        recording_status=status or ("pending" if duration > 0 and needs_recording(direction) else "not_needed"),
    )
    if created_at is not None:
        call.created_at = created_at
    db.add(call)
    db.commit()
    call_id = call.id
    db.close()
    return call_id


def add_recording(call_id, storage_key, mime_type="audio/mp4", size=4):
    db = SessionLocal()
    db.add(models.Recording(call_id=call_id, storage_key=storage_key,
                            mime_type=mime_type, size_bytes=size))
    db.query(models.Call).filter(models.Call.id == call_id).update(
        {models.Call.recording_status: "uploaded"})
    db.commit()
    db.close()


def ist(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=IST)


@pytest.fixture
def sample_calls(new_agent):
    """Two agents, five calls on fixed January 2026 dates (IST).

    Used by the calls list / export / stats tests. Returns the agents and a
    name -> call id map. c1 and c5 share a duration (sort tie-break)."""
    asha = new_agent(name="Asha")
    binu = new_agent(name="Binu")
    ids = {
        "c1": add_call(asha, "outgoing", ist(2026, 1, 10, 9, 0), 125, "+919800000001",
                       "Ravi Kumar", status="uploaded"),
        "c2": add_call(asha, "incoming", ist(2026, 1, 11, 10, 30), 30, "+919800000002", None),
        "c3": add_call(asha, "missed", ist(2026, 1, 12, 11, 0), 0, "+919800000003",
                       "50% Off_Shop"),
        "c4": add_call(binu, "outgoing", ist(2026, 1, 13, 12, 0), 600, "+919800000004",
                       '=HYPERLINK("x")', status="uploaded"),
        "c5": add_call(binu, "incoming", ist(2026, 1, 14, 23, 45), 125, "+919811111111",
                       "Meena"),
    }
    return SimpleNamespace(asha=asha, binu=binu, ids=ids)


@pytest.fixture
def fake_conversion(monkeypatch):
    """Replace ffmpeg: fake_conversion(b"out") makes conversions produce b"out"
    (an Exception instead makes them fail). Returns what each conversion was
    given, as (input bytes, source extension)."""
    from contextlib import contextmanager
    import shutil
    import tempfile
    from app.services import audio_convert

    def install(result):
        seen = []

        @contextmanager
        def fake(source, ext):
            seen.append((source.read(), ext))
            if isinstance(result, Exception):
                raise result
            work = tempfile.mkdtemp(prefix="fake-convert-")
            try:
                path = os.path.join(work, "out.m4a")
                with open(path, "wb") as f:
                    f.write(result)
                yield path
            finally:
                shutil.rmtree(work, ignore_errors=True)

        monkeypatch.setattr(audio_convert, "converted_to_m4a", fake)
        return seen

    return install


@pytest.fixture
def fake_trim(monkeypatch):
    """Replace ffmpeg in WhatsApp trimming (audio_trim.prepared_whatsapp_audio)
    for tests that upload placeholder bytes: the upload is stored as it came,
    or through audio_convert.converted_to_m4a (so fake_conversion still
    applies) when it needs conversion, and every file reads as 0 s long (so a
    merge never re-trims it). Returns the keep_sec of each upload. The real trimming
    is tested in test_whatsapp_privacy.py."""
    from contextlib import contextmanager
    import shutil
    import tempfile
    from app.services import audio_convert, audio_trim

    kept = []

    @contextmanager
    def fake(source, ext, keep_sec, needs_conversion):
        kept.append(keep_sec)
        if needs_conversion:
            with audio_convert.converted_to_m4a(source, ext) as path:
                yield audio_trim.PreparedAudio(path, audio_convert.TARGET_EXTENSION,
                                               audio_convert.TARGET_CONTENT_TYPE, 0.0, 0.0)
            return
        work = tempfile.mkdtemp(prefix="fake-trim-")
        try:
            path = os.path.join(work, "in" + (ext or ".m4a"))
            with open(path, "wb") as f:
                shutil.copyfileobj(source, f)
            yield audio_trim.PreparedAudio(path, ext, None, 0.0, 0.0)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    monkeypatch.setattr(audio_trim, "prepared_whatsapp_audio", fake)
    # A stored placeholder read back (merge, whatsapp_merge.trim_stored_recording) is 0 s too.
    monkeypatch.setattr(audio_trim, "probe_seconds", lambda path_or_url: 0.0)
    return kept
