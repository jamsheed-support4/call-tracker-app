"""Employee codes (users.workpulse_employee_id; API field employee_code).

What the database itself enforces (writes that skip the API's normalization),
and how AgentOut reads the column. API behaviour: test_admin_agents.py;
simultaneous assignments: test_employee_code_concurrency.py.
"""
import json
import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app import models
from app.core.employee_code import BAD_CHARACTERS, BLANK, TOO_LONG, normalize_employee_code
from app.db.session import SessionLocal
from app.schemas.agents import AgentOut
from app.services import agent_service
from app.services.errors import ValidationFailed

UPPER_CHECK = "ck_users_workpulse_employee_id_upper"
UNIQUE_INDEX = "uq_users_workpulse_employee_id"


def _insert_agent(code):
    """Insert an agent straight into the database; return the violated constraint or None."""
    db = SessionLocal()
    try:
        tag = uuid.uuid4().hex[:8]
        db.add(models.User(name=f"Agent {tag}", email=f"agent-{tag}@test.local", role="agent",
                           is_active=True, connect_code=f"TEST-{tag}", workpulse_employee_id=code))
        db.commit()
        return None
    except IntegrityError as e:
        db.rollback()
        return e.orig.diag.constraint_name
    finally:
        db.close()


# ---------- database constraints ----------

def test_db_rejects_lowercase_employee_code(clean_db):
    assert _insert_agent("osk-ang-0001") == UPPER_CHECK
    assert _insert_agent("OSK-ang-0001") == UPPER_CHECK


def test_db_rejects_duplicate_employee_code(clean_db):
    assert _insert_agent("OSK-ANG-0001") is None
    assert _insert_agent("OSK-ANG-0001") == UNIQUE_INDEX


def test_db_rejects_a_case_variant_of_a_stored_code(clean_db):
    assert _insert_agent("OSK-ANG-0001") is None
    assert _insert_agent("osk-ang-0001") == UPPER_CHECK


def test_db_allows_null_for_standalone_agents(clean_db):
    assert _insert_agent(None) is None
    assert _insert_agent(None) is None  # any number of unmapped agents


# ---------- the shared rules (app.core.employee_code) ----------

@pytest.mark.parametrize("raw, stored", [
    (None, None),
    ("OSK-ANG-0001", "OSK-ANG-0001"),
    ("  osk-ang-0001  ", "OSK-ANG-0001"),
    ("a.b_c-9", "A.B_C-9"),
    ("x" * 32, "X" * 32),
])
def test_normalize_accepts_and_uppercases(raw, stored):
    assert normalize_employee_code(raw) == stored


@pytest.mark.parametrize("raw, message", [
    ("", BLANK),
    ("  \t ", BLANK),
    ("x" * 33, TOO_LONG),
    ("OSK ANG", BAD_CHARACTERS),
    ("OSK/ANG", BAD_CHARACTERS),
    ("ÖSK-1", BAD_CHARACTERS),
])
def test_normalize_rejects_with_a_message(raw, message):
    with pytest.raises(ValueError) as e:
        normalize_employee_code(raw)
    assert str(e.value) == message


def test_service_callers_get_the_same_rules_as_validation_failed(clean_db):
    db = SessionLocal()
    try:
        with pytest.raises(ValidationFailed) as e:
            agent_service.create_agent(db, "X", f"{uuid.uuid4().hex}@test.local", None, employee_code="OSK ANG")
        assert e.value.message == BAD_CHARACTERS
        agent = agent_service.create_agent(db, "Y", f"{uuid.uuid4().hex}@test.local", None,
                                           employee_code=" osk-1 ")
        assert agent.workpulse_employee_id == "OSK-1"
    finally:
        db.close()


# ---------- AgentOut reads the column, exposes only employee_code ----------

def _agent_row(code):
    return models.User(id=str(uuid.uuid4()), name="A", email="a@test.local", role="agent",
                       is_active=True, connect_code="DIAL-TEST", workpulse_employee_id=code)


def _agent_dict(**code):
    return {"id": str(uuid.uuid4()), "name": "A", "email": "a@test.local", "role": "agent",
            "is_active": True, **code}


def test_agent_out_from_sqlalchemy_model():
    out = AgentOut.model_validate(_agent_row("OSK-ANG-0001"))
    assert out.employee_code == "OSK-ANG-0001"
    assert AgentOut.model_validate(_agent_row(None)).employee_code is None


def test_agent_out_from_dict_with_the_column_name():
    assert AgentOut.model_validate(_agent_dict(workpulse_employee_id="OSK-ANG-0001")).employee_code == "OSK-ANG-0001"


def test_agent_out_from_dict_with_the_api_name():
    assert AgentOut.model_validate(_agent_dict(employee_code="OSK-ANG-0001")).employee_code == "OSK-ANG-0001"


def test_agent_out_round_trips_through_its_own_dump():
    out = AgentOut.model_validate(_agent_row("OSK-ANG-0001"))
    assert AgentOut.model_validate(out.model_dump()).employee_code == "OSK-ANG-0001"


def test_agent_out_never_exposes_the_column_name():
    out = AgentOut.model_validate(_agent_row("OSK-ANG-0001"))
    for dumped in (out.model_dump(), out.model_dump(by_alias=True), json.loads(out.model_dump_json(by_alias=True))):
        assert dumped["employee_code"] == "OSK-ANG-0001"
        assert "workpulse_employee_id" not in dumped
