"""Unit tests for app.services.agent_service, called directly with a DB session
(no HTTP). The API behaviour is pinned separately in test_admin_agents.py."""
import ast
import re
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import models
from app.core.security import verify_password
from app.db.session import SessionLocal
from app.services import agent_service
from app.services.errors import Conflict, NotFound, ValidationFailed
from conftest import PASSWORD, add_call, add_device

CODE_RE = re.compile(r"^DIAL-[23456789A-HJKMNP-Z]{4}-[23456789A-HJKMNP-Z]{4}-[23456789A-HJKMNP-Z]{4}$")


@pytest.fixture
def db(clean_db):
    session = SessionLocal()
    yield session
    session.close()


def fresh(user_id):
    """The user row as a new session sees it, i.e. what was committed."""
    s = SessionLocal()
    try:
        return s.get(models.User, user_id)
    finally:
        s.close()


def user_count():
    s = SessionLocal()
    try:
        return s.query(models.User).count()
    finally:
        s.close()


def with_device(user):
    """A device row for a make_user() user, in the shape add_call() expects."""
    return SimpleNamespace(id=user.id, device_id=add_device(user.id))


# ---------- module rules ----------

@pytest.mark.parametrize("module", ["agent_service.py", "errors.py"])
def test_service_does_not_import_fastapi(module):
    path = Path(agent_service.__file__).parent / module
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "fastapi" not in imported and "starlette" not in imported


# ---------- create_agent ----------

def test_create_without_password(db):
    a = agent_service.create_agent(db, "Asha", "Asha@Example.COM", None)
    row = fresh(a.id)
    assert row.name == "Asha"
    assert row.email == "asha@example.com"
    assert row.role == "agent"
    assert row.is_active is True
    assert row.password_hash is None
    assert CODE_RE.match(row.connect_code)


def test_create_empty_password_means_none(db):
    a = agent_service.create_agent(db, "Asha", "asha@x.test", "")
    assert fresh(a.id).password_hash is None


def test_create_with_password_hashes_it(db):
    a = agent_service.create_agent(db, "Asha", "asha@x.test", PASSWORD)
    stored = fresh(a.id).password_hash
    assert stored != PASSWORD
    assert verify_password(PASSWORD, stored)


def test_create_short_password(db):
    with pytest.raises(ValidationFailed) as e:
        agent_service.create_agent(db, "Asha", "asha@x.test", "short")
    assert e.value.message == "Password must be at least 8 characters"
    assert user_count() == 0


def test_create_duplicate_email_any_case(db, make_user):
    make_user(email="taken@x.test")
    with pytest.raises(Conflict) as e:
        agent_service.create_agent(db, "Asha", "TAKEN@x.test", None)
    assert e.value.message == "A user with this email already exists"
    assert user_count() == 1


def test_create_checks_password_before_email(db, make_user):
    make_user(email="taken@x.test")
    with pytest.raises(ValidationFailed):
        agent_service.create_agent(db, "Asha", "taken@x.test", "short")


def test_create_gives_each_agent_a_different_code(db):
    a = agent_service.create_agent(db, "A", "a@x.test", None)
    b = agent_service.create_agent(db, "B", "b@x.test", None)
    assert a.connect_code != b.connect_code


# ---------- list_agents ----------

def test_list_agents_names_order_counts_and_no_admins(db, make_user):
    make_user(role="admin", name="Aaron Admin")
    binu = with_device(make_user(name="Binu"))
    asha = with_device(make_user(name="Asha"))
    make_user(name="Chitra", is_active=False)
    add_call(asha)
    add_call(asha)
    add_call(binu)

    rows = agent_service.list_agents(db)
    assert [(u.name, n) for u, n in rows] == [("Asha", 2), ("Binu", 1), ("Chitra", 0)]
    assert all(u.role == "agent" for u, _ in rows)


def test_list_agents_empty(db, make_user):
    make_user(role="admin")
    assert agent_service.list_agents(db) == []


# ---------- get_agent ----------

def test_get_agent(db, make_user):
    a = make_user()
    assert agent_service.get_agent(db, uuid.UUID(a.id)).id == a.id


def test_get_agent_unknown(db):
    with pytest.raises(NotFound) as e:
        agent_service.get_agent(db, uuid.uuid4())
    assert e.value.message == "Agent not found"


def test_get_agent_refuses_admins(db, make_user):
    admin = make_user(role="admin")
    with pytest.raises(NotFound):
        agent_service.get_agent(db, uuid.UUID(admin.id))


# ---------- update_agent ----------

def test_update_agent(db, make_user):
    a = with_device(make_user(name="Old"))
    add_call(a)
    agent, count = agent_service.update_agent(
        db, uuid.UUID(a.id), name="New", email="New@X.test", password="new-password-1")
    assert count == 1
    row = fresh(a.id)
    assert (row.name, row.email) == ("New", "new@x.test")
    assert verify_password("new-password-1", row.password_hash)
    assert agent.id == a.id


@pytest.mark.parametrize("password", [None, ""])
def test_update_blank_password_keeps_it(db, make_user, password):
    a = make_user()
    before = fresh(a.id).password_hash
    agent_service.update_agent(db, uuid.UUID(a.id), name=a.name, email=a.email, password=password)
    assert fresh(a.id).password_hash == before


def test_update_disable_and_enable(db, make_user):
    a = make_user()
    agent_service.update_agent(db, uuid.UUID(a.id), name=a.name, email=a.email, is_active=False)
    assert fresh(a.id).is_active is False
    # is_active omitted: status stays as it is.
    agent_service.update_agent(db, uuid.UUID(a.id), name=a.name, email=a.email)
    assert fresh(a.id).is_active is False
    agent_service.update_agent(db, uuid.UUID(a.id), name=a.name, email=a.email, is_active=True)
    assert fresh(a.id).is_active is True


def test_update_short_password(db, make_user):
    a = make_user(name="Old")
    with pytest.raises(ValidationFailed) as e:
        agent_service.update_agent(db, uuid.UUID(a.id), name="New", email=a.email, password="short")
    assert e.value.message == "Password must be at least 8 characters"
    assert fresh(a.id).name == "Old"


def test_update_email_clash(db, make_user):
    make_user(email="taken@x.test")
    a = make_user(name="Old")
    with pytest.raises(Conflict) as e:
        agent_service.update_agent(db, uuid.UUID(a.id), name="New", email="Taken@X.test")
    assert e.value.message == "A user with this email already exists"
    assert fresh(a.id).name == "Old"


def test_update_keeping_own_email_is_not_a_clash(db, make_user):
    a = make_user(email="asha@x.test")
    agent, _ = agent_service.update_agent(db, uuid.UUID(a.id), name="Asha 2", email="ASHA@x.test")
    assert agent.email == "asha@x.test"


def test_update_unknown_agent(db):
    with pytest.raises(NotFound):
        agent_service.update_agent(db, uuid.uuid4(), name="X", email="x@x.test")


def test_update_not_found_wins_over_bad_password(db):
    with pytest.raises(NotFound):
        agent_service.update_agent(db, uuid.uuid4(), name="X", email="x@x.test", password="short")


# ---------- regenerate_connect_code ----------

def test_regenerate_connect_code(db, make_user):
    a = with_device(make_user())
    add_call(a)
    old = fresh(a.id).connect_code
    agent, count = agent_service.regenerate_connect_code(db, uuid.UUID(a.id))
    new = fresh(a.id).connect_code
    assert new != old
    assert CODE_RE.match(new)
    assert agent.connect_code == new
    assert count == 1


def test_regenerate_unknown_agent(db):
    with pytest.raises(NotFound):
        agent_service.regenerate_connect_code(db, uuid.uuid4())


# ---------- delete_agent ----------

def test_delete_agent_without_calls_removes_device(db, make_user):
    a = make_user()
    add_device(a.id)
    agent_service.delete_agent(db, uuid.UUID(a.id))
    assert fresh(a.id) is None
    s = SessionLocal()
    try:
        assert s.query(models.Device).filter(models.Device.user_id == a.id).count() == 0
    finally:
        s.close()


def test_delete_blocked_when_agent_has_calls(db, make_user):
    a = with_device(make_user())
    add_call(a)
    add_call(a)
    with pytest.raises(Conflict) as e:
        agent_service.delete_agent(db, uuid.UUID(a.id))
    assert e.value.message == "Cannot delete: this agent has 2 calls. Disable them instead."
    assert fresh(a.id) is not None


def test_delete_blocked_by_other_users_call_on_agents_device(db, make_user):
    a = with_device(make_user())
    other = make_user()
    add_call(a, user_id=other.id)
    with pytest.raises(Conflict):
        agent_service.delete_agent(db, uuid.UUID(a.id))
    assert fresh(a.id) is not None


def test_delete_unknown_agent(db):
    with pytest.raises(NotFound):
        agent_service.delete_agent(db, uuid.uuid4())


def test_delete_refuses_admins(db, make_user):
    admin = make_user(role="admin")
    with pytest.raises(NotFound):
        agent_service.delete_agent(db, uuid.UUID(admin.id))
    assert fresh(admin.id) is not None


# ---------- call_count: one definition everywhere ----------

def test_call_count_includes_calls_on_agents_devices(db, make_user):
    a = with_device(make_user(name="Asha"))
    other = with_device(make_user(name="Binu"))
    add_call(a)                     # a's own call on a's device
    add_call(a, user_id=other.id)   # on a's device, attributed to Binu
    add_call(other)                 # Binu's own call: not a's

    counts = {u.name: n for u, n in agent_service.list_agents(db)}
    assert counts == {"Asha": 2, "Binu": 2}

    _, n = agent_service.update_agent(db, uuid.UUID(a.id), name="Asha", email=fresh(a.id).email)
    assert n == 2
    _, n = agent_service.regenerate_connect_code(db, uuid.UUID(a.id))
    assert n == 2
    with pytest.raises(Conflict) as e:
        agent_service.delete_agent(db, uuid.UUID(a.id))
    assert "has 2 calls" in e.value.message


def test_call_count_does_not_double_count(db, make_user):
    # A call that is both attributed to the agent and on their device counts once.
    a = with_device(make_user())
    add_call(a)
    assert agent_service.call_count(db, fresh(a.id)) == 1


def test_list_and_delete_agree_on_zero(db, make_user):
    a = make_user()
    add_device(a.id)
    [(_, n)] = agent_service.list_agents(db)
    assert n == 0
    agent_service.delete_agent(db, uuid.UUID(a.id))


# ---------- unique-email race: the DB constraint backs up the early check ----------

@pytest.fixture
def skip_email_check(monkeypatch):
    """Simulate a concurrent request: the early check sees no clash, but by
    commit time another user holds the email."""
    monkeypatch.setattr(agent_service, "email_taken", lambda *a, **kw: False)


def test_create_email_race_is_conflict(db, make_user, skip_email_check):
    make_user(email="taken@x.test")
    with pytest.raises(Conflict) as e:
        agent_service.create_agent(db, "Asha", "taken@x.test", None)
    assert e.value.message == "A user with this email already exists"
    assert user_count() == 1
    # The session was rolled back and is usable again.
    assert agent_service.create_agent(db, "Asha", "free@x.test", None).email == "free@x.test"


def test_update_email_race_is_conflict(db, make_user, skip_email_check):
    make_user(email="taken@x.test")
    a = make_user(name="Old", email="old@x.test")
    with pytest.raises(Conflict):
        agent_service.update_agent(db, uuid.UUID(a.id), name="New", email="taken@x.test")
    row = fresh(a.id)
    assert (row.name, row.email) == ("Old", "old@x.test")


def test_other_integrity_errors_are_not_reported_as_email(db, make_user, monkeypatch):
    from sqlalchemy.exc import IntegrityError
    taken_code = make_user().connect_code
    monkeypatch.setattr(agent_service.connect_code, "unique_code", lambda db: taken_code)
    with pytest.raises(IntegrityError):
        agent_service.create_agent(db, "Asha", "asha@x.test", None)


# ---------- emails: stored lowercase, compared ignoring case ----------

def test_create_clashes_with_legacy_mixed_case_email(db, make_user):
    make_user(email="Legacy@X.test")  # a row written before normalisation
    with pytest.raises(Conflict):
        agent_service.create_agent(db, "Asha", "legacy@x.test", None)


def test_update_clashes_with_legacy_mixed_case_email(db, make_user):
    make_user(email="Legacy@X.test")
    a = make_user()
    with pytest.raises(Conflict):
        agent_service.update_agent(db, uuid.UUID(a.id), name="X", email="LEGACY@x.TEST")


def test_update_lowercases_own_legacy_mixed_case_email(db, make_user):
    a = make_user(email="Mine@X.test")
    agent, _ = agent_service.update_agent(db, uuid.UUID(a.id), name="X", email="Mine@X.test")
    assert fresh(a.id).email == "mine@x.test"


def test_create_admin_script_lowercases_and_checks_case_insensitively(db, make_user, monkeypatch):
    from scripts import create_admin

    answers = iter(["Root", "  Root@Example.COM ", PASSWORD])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    create_admin.main()
    s = SessionLocal()
    try:
        row = s.query(models.User).filter(models.User.role == "admin").one()
        assert row.email == "root@example.com"
    finally:
        s.close()

    answers = iter(["Again", "ROOT@example.com", PASSWORD])
    with pytest.raises(SystemExit):
        create_admin.main()
    assert user_count() == 1


def test_create_admin_script_rejects_password_over_72_bytes(db, monkeypatch, capsys):
    from scripts import create_admin

    answers = iter(["Root", "root@example.com", "é" * 37])  # 74 bytes
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    with pytest.raises(SystemExit) as e:
        create_admin.main()
    assert e.value.code == 1
    assert "Password must be at most 72 bytes" in capsys.readouterr().out
    assert user_count() == 0

    answers = iter(["Root", "root@example.com", "é" * 36])  # exactly 72 bytes
    create_admin.main()
    assert user_count() == 1
