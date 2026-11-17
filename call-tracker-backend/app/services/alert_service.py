"""Alerts: creation (always through create_alert -> notify), auto-resolution,
and the admin list / read endpoints.

Takes a DB session and plain values, never FastAPI types. Never commits on
create/resolve (the caller's transaction does); the read endpoints commit.

Rules:
- At most one open alert per (agent, type): the partial unique index
  uq_alerts_agent_type_open, used here with ON CONFLICT DO NOTHING, so even two
  racing runs can't duplicate one.
- No alert is created outside office hours.
"""
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Literal, Optional

from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import models
from app.core import office_hours
from app.models.utils import new_uuid

# Under uvicorn's logger so INFO lines reach the console (and Render logs).
log = logging.getLogger("uvicorn.error.alerts")

AGENT_OFFLINE = "agent_offline"
AGENT_OFFLINE_LONG = "agent_offline_long"
FREQUENT_OFFLINE = "frequent_offline"
NEVER_SYNCED = "never_synced"
OFFLINE_TYPES = (AGENT_OFFLINE, AGENT_OFFLINE_LONG)

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

AlertStatus = Literal["open", "resolved", "all"]


def notify(alert: models.Alert) -> None:
    """Delivery hook, called once for every new alert. In-dashboard only for
    now (the row is what the dashboard shows); plug email / WhatsApp in here."""
    log.info("Alert %s for agent %s: %s", alert.type, alert.agent_id, alert.title)


def create_alert(
    db: Session,
    *,
    agent_id: str,
    type: str,
    severity: str,
    title: str,
    at: datetime,
    detail: Optional[str] = None,
    episode_id: Optional[str] = None,
) -> Optional[models.Alert]:
    """Create an open alert and notify() it. Returns None (and does nothing)
    if one of this type is already open for the agent, or `at` is outside
    office hours."""
    if not office_hours.is_office_time(at):
        return None
    stmt = (
        insert(models.Alert)
        .values(id=new_uuid(), agent_id=str(agent_id), type=type, severity=severity,
                title=title, detail=detail, episode_id=episode_id, created_at=at)
        .on_conflict_do_nothing(index_elements=["agent_id", "type"],
                                index_where=text("resolved_at IS NULL"))
        .returning(models.Alert.id)
    )
    alert_id = db.execute(stmt).scalar()
    if alert_id is None:
        return None
    alert = db.get(models.Alert, alert_id)
    notify(alert)
    return alert


def resolve_alerts(db: Session, agent_id: str, types: Iterable[str], at: datetime) -> int:
    """Resolve the agent's open alerts of these types at `at`. Returns how many."""
    return (
        db.query(models.Alert)
        .filter(models.Alert.agent_id == str(agent_id),
                models.Alert.type.in_(tuple(types)),
                models.Alert.resolved_at.is_(None))
        .update({models.Alert.resolved_at: at}, synchronize_session=False)
    )


# ---------- admin endpoints ----------

@dataclass
class AlertRow:
    id: str
    agent_id: str
    agent_name: str
    type: str
    severity: str
    title: str
    detail: Optional[str]
    created_at: datetime
    resolved_at: Optional[datetime]
    read_at: Optional[datetime]


def _unread_filter():
    return models.Alert.resolved_at.is_(None) & models.Alert.read_at.is_(None)


def unread_count(db: Session) -> int:
    """Open alerts nobody has marked read (what the bell shows)."""
    return db.query(func.count(models.Alert.id)).filter(_unread_filter()).scalar()


def list_alerts(
    db: Session,
    *,
    status: AlertStatus = "open",
    agent_id: Optional[uuid.UUID] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> tuple[list[AlertRow], int]:
    """Newest first. since/until filter created_at, [since, until)."""
    q = (
        db.query(models.Alert, models.User.name)
        .join(models.User, models.User.id == models.Alert.agent_id)
    )
    if status == "open":
        q = q.filter(models.Alert.resolved_at.is_(None))
    elif status == "resolved":
        q = q.filter(models.Alert.resolved_at.is_not(None))
    if agent_id is not None:
        q = q.filter(models.Alert.agent_id == str(agent_id))
    if since is not None:
        q = q.filter(models.Alert.created_at >= since)
    if until is not None:
        q = q.filter(models.Alert.created_at < until)
    total = q.count()
    rows = (
        q.order_by(models.Alert.created_at.desc(), models.Alert.id)
        .limit(limit).offset(offset).all()
    )
    return [
        AlertRow(id=a.id, agent_id=a.agent_id, agent_name=name, type=a.type, severity=a.severity,
                 title=a.title, detail=a.detail, created_at=a.created_at,
                 resolved_at=a.resolved_at, read_at=a.read_at)
        for a, name in rows
    ], total


def mark_read(db: Session, alert_id: str, at: datetime) -> bool:
    """Mark one alert read (keeps the first read time). False if it doesn't exist."""
    alert = db.get(models.Alert, alert_id)
    if alert is None:
        return False
    if alert.read_at is None:
        alert.read_at = at
    db.commit()
    return True


def mark_all_read(db: Session, at: datetime) -> int:
    """Mark every unread open alert read. Returns how many."""
    n = db.query(models.Alert).filter(_unread_filter()).update(
        {models.Alert.read_at: at}, synchronize_session=False)
    db.commit()
    return n
