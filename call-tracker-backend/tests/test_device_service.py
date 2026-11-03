"""Unit tests for app.services.device_service, called directly with a DB session
(no HTTP). The API behaviour is pinned separately in test_devices.py."""
import ast
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from jose import jwt
from sqlalchemy.exc import IntegrityError

from app import models
from app.core.security import ALGORITHM, SECRET_KEY
from app.db.session import SessionLocal
from app.services import device_service
from app.services.device_service import DEVICE_NOT_ACTIVE, INVALID_CONNECT_CODE
from app.services.errors import Unauthorized
from conftest import add_device, set_active

PHONE = dict(brand="samsung", model="SM-A15", android_version="14", tracked_sim_id="sim-1")


@pytest.fixture
def db(clean_db):
    session = SessionLocal()
    yield session
    session.close()


def fresh(model, row_id):
    """The row as a new session sees it, i.e. what was committed."""
    s = SessionLocal()
    try:
        return s.get(model, row_id)
    finally:
        s.close()


def devices_of(user_id):
    s = SessionLocal()
    try:
        return s.query(models.Device).filter(models.Device.user_id == user_id).all()
    finally:
        s.close()


def claims(token):
    return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])


def test_service_does_not_import_fastapi():
    tree = ast.parse(Path(device_service.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "fastapi" not in imported and "starlette" not in imported


# ---------- connect ----------

def test_connect_pairs_phone_and_issues_bound_token(db, make_user):
    a = make_user(role="agent", name="Asha")
    p = device_service.connect_device(db, a.connect_code, **PHONE)

    assert p.agent.id == a.id
    dev = fresh(models.Device, p.device.id)
    assert (dev.user_id, dev.brand, dev.model, dev.android_version, dev.tracked_sim_id) == (
        a.id, "samsung", "SM-A15", "14", "sim-1")
    assert dev.session_token
    assert fresh(models.User, a.id).current_device_id == dev.id

    c = claims(p.access_token)
    assert c == {"sub": a.id, "role": "agent", "did": dev.id, "dsn": dev.session_token}


def test_connect_without_device_info(db, make_user):
    a = make_user(role="agent")
    p = device_service.connect_device(db, a.connect_code)
    dev = fresh(models.Device, p.device.id)
    assert (dev.brand, dev.model, dev.android_version, dev.tracked_sim_id) == (None,) * 4
    assert dev.session_token


def test_connect_code_typing_is_forgiving(db, make_user):
    a = make_user(role="agent")
    typed = a.connect_code.lower().replace("-", " ")
    assert device_service.connect_device(db, typed).agent.id == a.id


@pytest.mark.parametrize("code", ["DIAL-2222-3333-4444", "", None])
def test_connect_unknown_code(db, make_user, code):
    make_user(role="agent")
    with pytest.raises(Unauthorized) as e:
        device_service.connect_device(db, code)
    assert e.value.message == INVALID_CONNECT_CODE


def test_connect_disabled_agent_same_error_and_no_device(db, make_user):
    a = make_user(role="agent", is_active=False)
    with pytest.raises(Unauthorized) as e:
        device_service.connect_device(db, a.connect_code, **PHONE)
    assert e.value.message == INVALID_CONNECT_CODE
    assert devices_of(a.id) == []


def test_connect_after_agent_disabled(db, make_user):
    a = make_user(role="agent")
    device_service.connect_device(db, a.connect_code)
    set_active(a.id, False)
    db.expire_all()
    with pytest.raises(Unauthorized):
        device_service.connect_device(db, a.connect_code)


# ---------- rotation: newest device wins ----------

def test_second_pairing_rotates_session_and_rejects_old_token(db, make_user):
    a = make_user(role="agent")
    first = claims(device_service.connect_device(db, a.connect_code, brand="old").access_token)
    second = claims(device_service.connect_device(db, a.connect_code, brand="new").access_token)

    # Same row is reused (one device per user), but with a new session.
    assert first["did"] == second["did"]
    assert first["dsn"] != second["dsn"]
    assert len(devices_of(a.id)) == 1
    assert fresh(models.Device, second["did"]).brand == "new"

    user = db.get(models.User, a.id)
    db.refresh(user)
    with pytest.raises(Unauthorized) as e:
        device_service.check_device_binding(db, user, first["did"], first["dsn"])
    assert e.value.message == DEVICE_NOT_ACTIVE
    device_service.check_device_binding(db, user, second["did"], second["dsn"])  # no raise


def test_binding_without_claims_passes(db, make_user):
    a = make_user(role="agent")
    user = db.get(models.User, a.id)
    device_service.check_device_binding(db, user, None, None)  # legacy / admin token


def test_binding_other_device_id_rejected(db, make_user):
    a = make_user(role="agent")
    c = claims(device_service.connect_device(db, a.connect_code).access_token)
    user = db.get(models.User, a.id)
    with pytest.raises(Unauthorized):
        device_service.check_device_binding(
            db, user, "00000000-0000-0000-0000-000000000000", c["dsn"])


def test_binding_session_only_checks_current_device(db, make_user):
    a = make_user(role="agent")
    c = claims(device_service.connect_device(db, a.connect_code).access_token)
    user = db.get(models.User, a.id)
    device_service.check_device_binding(db, user, None, c["dsn"])
    with pytest.raises(Unauthorized):
        device_service.check_device_binding(db, user, None, "not-the-session")


# ---------- register / upsert ----------

def test_register_creates_then_reuses_device(db, make_user):
    a = make_user(role="agent")
    user = db.get(models.User, a.id)

    d1 = device_service.register_device(db, user, **PHONE)
    assert fresh(models.User, a.id).current_device_id == d1.id
    assert fresh(models.Device, d1.id).session_token is None  # register never starts a session

    # Empty values keep what is stored; supplied ones overwrite.
    d2 = device_service.register_device(db, user, model="SM-A25", brand="")
    assert d2.id == d1.id
    row = fresh(models.Device, d1.id)
    assert (row.brand, row.model, row.android_version, row.tracked_sim_id) == (
        "samsung", "SM-A25", "14", "sim-1")
    assert len(devices_of(a.id)) == 1


def test_register_keeps_pairing_session(db, make_user):
    a = make_user(role="agent")
    c = claims(device_service.connect_device(db, a.connect_code).access_token)
    user = db.get(models.User, a.id)
    db.refresh(user)

    device_service.register_device(db, user, brand="xiaomi")
    assert fresh(models.Device, c["did"]).session_token == c["dsn"]
    device_service.check_device_binding(db, user, c["did"], c["dsn"])  # still valid


def test_upsert_new_session_on_existing_device(db, make_user):
    a = make_user(role="agent")
    user = db.get(models.User, a.id)
    d = device_service.upsert_device(db, user)
    assert d.session_token is None
    d = device_service.upsert_device(db, user, new_session=True)
    s1 = fresh(models.Device, d.id).session_token
    d = device_service.upsert_device(db, user, new_session=True)
    s2 = fresh(models.Device, d.id).session_token
    assert s1 and s2 and s1 != s2


# ---------- one device per user: the DB constraint and the insert race ----------

def test_db_refuses_second_device_row(make_user):
    a = make_user(role="agent")
    add_device(a.id)
    with pytest.raises(IntegrityError, match="uq_devices_user_id"):
        add_device(a.id)


@pytest.fixture
def lose_insert_race(monkeypatch):
    """Simulate a concurrent request: upsert_device's first lookup finds no
    device, but before it inserts, another request has committed one."""
    real = device_service._device_of
    state = {"winner": None, "lookups": 0}

    def racing(db, user):
        state["lookups"] += 1
        if state["lookups"] == 1:
            state["winner"] = add_device(user.id, brand="winner", model="W1")
            return None
        return real(db, user)

    monkeypatch.setattr(device_service, "_device_of", racing)
    return state


def test_upsert_race_reuses_existing_row(db, make_user, lose_insert_race):
    a = make_user(role="agent")
    user = db.get(models.User, a.id)

    d = device_service.upsert_device(db, user, model="M2", android_version="14")

    assert lose_insert_race["lookups"] == 2  # the insert failed and it looked again
    assert d.id == lose_insert_race["winner"]
    assert [x.id for x in devices_of(a.id)] == [d.id]
    row = fresh(models.Device, d.id)
    assert (row.brand, row.model, row.android_version) == ("winner", "M2", "14")
    assert fresh(models.User, a.id).current_device_id == d.id


def test_connect_race_gets_token_for_existing_row(db, make_user, lose_insert_race):
    a = make_user(role="agent")
    p = device_service.connect_device(db, a.connect_code)

    c = claims(p.access_token)
    assert c["did"] == lose_insert_race["winner"]
    assert c["dsn"] == fresh(models.Device, c["did"]).session_token  # session rotated onto it
    user = db.get(models.User, a.id)
    db.refresh(user)
    device_service.check_device_binding(db, user, c["did"], c["dsn"])  # no raise


def test_upsert_other_integrity_errors_still_raise(db):
    ghost = models.User(id=str(uuid.uuid4()), name="Ghost", email="g@x.test", role="agent")
    with pytest.raises(IntegrityError, match="devices_user_id_fkey"):
        device_service.upsert_device(db, ghost)  # user row doesn't exist: FK, not uniqueness


# ---------- heartbeat ----------

def test_heartbeat_stamps_device(db, make_user):
    a = make_user(role="agent")
    user = db.get(models.User, a.id)
    d = device_service.register_device(db, user)

    before = datetime.now(timezone.utc)
    synced_at = device_service.record_heartbeat(db, user)
    assert synced_at is not None and synced_at >= before
    assert fresh(models.Device, d.id).last_synced_at == synced_at


def test_heartbeat_without_device(db, make_user):
    a = make_user(role="agent")
    user = db.get(models.User, a.id)
    assert device_service.record_heartbeat(db, user) is None
    assert devices_of(a.id) == []
