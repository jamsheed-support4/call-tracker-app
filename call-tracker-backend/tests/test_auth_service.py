"""Unit tests for app.services.auth_service, called directly with a DB session
(no HTTP). The API behaviour is pinned separately in test_auth.py and
test_admin_agents.py (change-password)."""
import ast
import time
import uuid
from pathlib import Path

import pytest
from jose import jwt

from app import models
from app.core import security
from app.core.security import ALGORITHM, SECRET_KEY, TOKEN_EXPIRE_HOURS, verify_password
from app.db.session import SessionLocal
from app.services import auth_service
from app.services.auth_service import (
    INVALID_CREDENTIALS, INVALID_TOKEN, NEW_PASSWORD_SAME, NEW_PASSWORD_TOO_SHORT,
    PASSWORD_TOO_LONG, WRONG_CURRENT_PASSWORD,
)
from app.services.errors import Unauthorized, ValidationFailed, WrongPassword
from conftest import PASSWORD, set_active


@pytest.fixture
def db(clean_db):
    session = SessionLocal()
    yield session
    session.close()


def stored_hash(user_id):
    """The password hash as a new session sees it, i.e. what was committed."""
    s = SessionLocal()
    try:
        return s.get(models.User, user_id).password_hash
    finally:
        s.close()


def claims(token):
    return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])


# ---------- module rules ----------

def test_service_does_not_import_fastapi():
    tree = ast.parse(Path(auth_service.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "fastapi" not in imported and "starlette" not in imported


# ---------- login ----------

def test_admin_login_success(db, make_user):
    a = make_user(role="admin", email="boss@x.test")
    result = auth_service.login(db, "boss@x.test", PASSWORD)
    assert result.user.id == a.id
    c = claims(result.access_token)
    assert c["sub"] == a.id
    assert c["role"] == "admin"
    assert "did" not in c and "dsn" not in c


def test_admin_token_expires_after_12_hours(db, make_user):
    make_user(role="admin", email="boss@x.test")
    exp = claims(auth_service.login(db, "boss@x.test", PASSWORD).access_token)["exp"]
    assert abs(exp - (time.time() + TOKEN_EXPIRE_HOURS * 3600)) < 60


def test_login_email_is_case_insensitive(db, make_user):
    a = make_user(role="admin", email="boss@x.test")
    assert auth_service.login(db, "BOSS@X.Test", PASSWORD).user.id == a.id


def test_login_matches_mixed_case_stored_email(db, make_user):
    # A row stored before emails were normalised.
    a = make_user(role="admin", email="Boss@X.Test")
    for typed in ("Boss@X.Test", "boss@x.test", "BOSS@X.TEST"):
        assert auth_service.login(db, typed, PASSWORD).user.id == a.id


def test_agent_is_blocked_even_with_right_password(db, make_user):
    a = make_user(role="agent")
    with pytest.raises(Unauthorized) as e:
        auth_service.login(db, a.email, PASSWORD)
    assert e.value.message == INVALID_CREDENTIALS == "Incorrect email or password"


def test_disabled_admin_gets_the_generic_error(db, make_user):
    a = make_user(role="admin", is_active=False)
    with pytest.raises(Unauthorized) as e:
        auth_service.login(db, a.email, PASSWORD)
    assert e.value.message == INVALID_CREDENTIALS


def test_wrong_password(db, make_user):
    a = make_user(role="admin")
    with pytest.raises(Unauthorized) as e:
        auth_service.login(db, a.email, "wrong-password")
    assert e.value.message == INVALID_CREDENTIALS


def test_unknown_email(db, make_user):
    make_user(role="admin")
    with pytest.raises(Unauthorized) as e:
        auth_service.login(db, "nobody@x.test", PASSWORD)
    assert e.value.message == INVALID_CREDENTIALS


def test_user_without_password_cannot_log_in(db, make_user):
    a = make_user(role="admin", with_password=False)
    with pytest.raises(Unauthorized) as e:
        auth_service.login(db, a.email, "")
    assert e.value.message == INVALID_CREDENTIALS


# ---------- login: every failure costs one bcrypt check ----------

@pytest.fixture
def bcrypt_checks(monkeypatch):
    """Records the hash of every bcrypt verification, still running it for real."""
    seen = []
    real_verify = security.pwd_context.verify

    def spy(secret, hashed, *args, **kwargs):
        seen.append(hashed)
        return real_verify(secret, hashed, *args, **kwargs)

    monkeypatch.setattr(security.pwd_context, "verify", spy)
    return seen


@pytest.mark.parametrize("case", ["unknown", "agent", "no_password"])
def test_failure_without_a_real_hash_checks_the_dummy_hash(db, make_user, bcrypt_checks, case):
    email = {
        "unknown": lambda: "nobody@x.test",
        "agent": lambda: make_user(role="agent").email,
        "no_password": lambda: make_user(role="admin", with_password=False).email,
    }[case]()
    with pytest.raises(Unauthorized) as e:
        auth_service.login(db, email, PASSWORD)
    assert e.value.message == INVALID_CREDENTIALS
    assert bcrypt_checks == [security.DUMMY_PASSWORD_HASH]


@pytest.mark.parametrize("is_active, password", [(True, "wrong-password"), (False, PASSWORD)])
def test_failure_with_a_real_hash_checks_only_that_hash(db, make_user, bcrypt_checks, is_active, password):
    a = make_user(role="admin", is_active=is_active)
    with pytest.raises(Unauthorized):
        auth_service.login(db, a.email, password)
    assert bcrypt_checks == [stored_hash(a.id)]


def test_dummy_hash_costs_the_same_as_real_hashes():
    # Same scheme and cost as a freshly made hash, so the check takes as long.
    real = security.hash_password("anything")
    assert security.DUMMY_PASSWORD_HASH[:7] == real[:7] == "$2b$12$"
    assert not security.verify_password(PASSWORD, security.DUMMY_PASSWORD_HASH)


# ---------- change_password ----------

def admin_row(db, make_user):
    a = make_user(role="admin")
    return db.get(models.User, a.id)


def test_change_password_success(db, make_user):
    user = admin_row(db, make_user)
    auth_service.change_password(db, user, PASSWORD, "brand-new-pass")
    stored = stored_hash(user.id)
    assert verify_password("brand-new-pass", stored)
    assert not verify_password(PASSWORD, stored)


def test_change_password_exactly_min_length(db, make_user):
    user = admin_row(db, make_user)
    auth_service.change_password(db, user, PASSWORD, "12345678")
    assert verify_password("12345678", stored_hash(user.id))


@pytest.mark.parametrize("current, new, message", [
    ("wrong-password", "brand-new-pass", WRONG_CURRENT_PASSWORD),
    (PASSWORD, "short", NEW_PASSWORD_TOO_SHORT),
    (PASSWORD, PASSWORD, NEW_PASSWORD_SAME),
    # Order: the current password is checked first, then length, then sameness.
    ("wrong-password", "short", WRONG_CURRENT_PASSWORD),
    ("1234567", "1234567", WRONG_CURRENT_PASSWORD),
    (PASSWORD, "x" * 73, PASSWORD_TOO_LONG),
    (PASSWORD, "é" * 37, PASSWORD_TOO_LONG),  # 37 characters, 74 bytes
    ("wrong-password", "x" * 73, WRONG_CURRENT_PASSWORD),
])
def test_change_password_rules(db, make_user, current, new, message):
    user = admin_row(db, make_user)
    before = stored_hash(user.id)
    with pytest.raises(ValidationFailed) as e:
        auth_service.change_password(db, user, current, new)
    assert e.value.message == message
    assert stored_hash(user.id) == before


def test_wrong_current_password_is_a_wrong_password_error(db, make_user):
    # The route throttles WrongPassword only; the other rules are plain ValidationFailed.
    user = admin_row(db, make_user)
    with pytest.raises(WrongPassword):
        auth_service.change_password(db, user, "wrong-password", "brand-new-pass")
    for new in ("short", "x" * 73, PASSWORD):
        with pytest.raises(ValidationFailed) as e:
            auth_service.change_password(db, user, PASSWORD, new)
        assert not isinstance(e.value, WrongPassword)


@pytest.mark.parametrize("new", ["x" * 72, "é" * 36, "€" * 24])  # each exactly 72 bytes
def test_change_password_exactly_max_bytes(db, make_user, new):
    user = admin_row(db, make_user)
    auth_service.change_password(db, user, PASSWORD, new)
    assert verify_password(new, stored_hash(user.id))


def test_password_too_long_counts_utf8_bytes():
    assert not auth_service.password_too_long("x" * 72)
    assert auth_service.password_too_long("x" * 73)
    assert not auth_service.password_too_long("€" * 24)  # 72 bytes
    assert auth_service.password_too_long("€" * 25)      # 75 bytes, 25 characters


def test_change_password_messages():
    assert WRONG_CURRENT_PASSWORD == "Current password is incorrect"
    assert NEW_PASSWORD_TOO_SHORT == "New password must be at least 8 characters"
    assert NEW_PASSWORD_SAME == "New password must be different from the current password"
    assert PASSWORD_TOO_LONG == "Password must be at most 72 bytes"


# ---------- active_user ----------

def test_active_user(db, make_user):
    a = make_user(role="agent")
    assert auth_service.active_user(db, a.id).id == a.id


def test_active_user_unknown(db, make_user):
    with pytest.raises(Unauthorized) as e:
        auth_service.active_user(db, str(uuid.uuid4()))
    assert e.value.message == INVALID_TOKEN == "Invalid or expired token"


def test_active_user_disabled(db, make_user):
    a = make_user(role="admin")
    set_active(a.id, False)
    with pytest.raises(Unauthorized) as e:
        auth_service.active_user(db, a.id)
    assert e.value.message == INVALID_TOKEN
