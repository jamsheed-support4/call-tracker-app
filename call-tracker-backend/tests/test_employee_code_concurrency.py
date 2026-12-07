"""Two admins assign different employee codes to the same unmapped agent at once.

Needs real, separately committing connections, so it runs only against the
shared test database (never inside a single rolled-back transaction).
"""
import threading
import time
import uuid

from sqlalchemy import text

from app import models
from app.db.session import SessionLocal, engine
from app.services import agent_service, connect_code
from app.services.errors import Conflict

WAIT = 10  # seconds; generous so a slow machine never flakes


def _new_unmapped_agent():
    db = SessionLocal()
    try:
        tag = uuid.uuid4().hex[:8]
        agent = models.User(name=f"Agent {tag}", email=f"agent-{tag}@test.local", role="agent",
                            is_active=True, connect_code=connect_code.unique_code(db))
        db.add(agent)
        db.commit()
        return agent.id, agent.name, agent.email
    finally:
        db.close()


def _someone_waits_on_a_lock():
    with engine.connect() as conn:
        return conn.scalar(text(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock'")) > 0


def test_concurrent_assignment_only_one_wins(clean_db, monkeypatch):
    """A reads the agent and passes its checks, then pauses; B tries meanwhile.

    A resumes once B is blocked on the agent's row lock (or B has finished, as
    it would without a lock). Exactly one assignment may succeed; the other
    gets the immutable-mapping error and never overwrites the winner's code.
    """
    agent_id, name, email = _new_unmapped_agent()
    tag = uuid.uuid4().hex[:8].upper()
    code_a, code_b = f"OSK-{tag}-A", f"OSK-{tag}-B"  # unique: never "taken" by leftover rows
    a_checked, b_started, b_done = threading.Event(), threading.Event(), threading.Event()
    real_check = agent_service._check_employee_code

    def check_then_pause(db, employee_code, exclude_id=None):
        real_check(db, employee_code, exclude_id)
        if threading.current_thread().name == "A":
            a_checked.set()
            assert b_started.wait(WAIT)
            deadline = time.monotonic() + WAIT
            while not b_done.is_set() and not _someone_waits_on_a_lock():
                assert time.monotonic() < deadline, "B neither finished nor waited on a lock"
                time.sleep(0.05)

    monkeypatch.setattr(agent_service, "_check_employee_code", check_then_pause)
    results = {}

    def assign(who, code):
        if who == "B":
            assert a_checked.wait(WAIT)
            b_started.set()
        db = SessionLocal()
        try:
            agent_service.update_agent(db, uuid.UUID(agent_id), name=name, email=email,
                                       employee_code=code, update_employee_code=True)
            results[who] = "ok"
        except Conflict as e:
            results[who] = e.message
        finally:
            db.close()
            if who == "B":
                b_done.set()

    threads = [threading.Thread(target=assign, name=who, args=(who, code))
               for who, code in (("A", code_a), ("B", code_b))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT * 3)
    assert not any(t.is_alive() for t in threads)

    assert results == {"A": "ok", "B": agent_service.EMPLOYEE_CODE_IMMUTABLE}
    db = SessionLocal()
    try:
        assert db.get(models.User, agent_id).workpulse_employee_id == code_a
    finally:
        db.close()
