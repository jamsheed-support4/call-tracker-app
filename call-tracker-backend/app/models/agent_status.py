from sqlalchemy import (
    CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import UUID

from app.db.session import Base
from app.models.utils import new_uuid, utcnow

CHECK_STATUSES = ("online", "offline", "never_synced")
ALERT_TYPES = ("agent_offline", "agent_offline_long", "frequent_offline", "never_synced")
ALERT_SEVERITIES = ("high", "medium", "low")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# agent_id cascades on delete: deleting an agent (only allowed with zero calls)
# takes their status history and alerts with it.

# One office-hours status check of one agent (written by the 30-minute job).
class AgentStatusCheck(Base):
    __tablename__ = "agent_status_checks"

    id = Column(UUID(as_uuid=False), primary_key=True, default=new_uuid)
    agent_id = Column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    slot_at = Column(DateTime(timezone=True), nullable=False)  # office-time slot (09:45, 10:15 ...)
    status = Column(String, nullable=False)
    last_seen_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)

    __table_args__ = (
        # A slot is recorded at most once per agent, however many runs happen.
        UniqueConstraint("agent_id", "slot_at", name="uq_agent_status_checks_agent_slot"),
        Index("ix_agent_status_checks_slot_at", "slot_at"),  # retention + timeline
        CheckConstraint(_in("status", CHECK_STATUSES), name="ck_agent_status_checks_status"),
    )


# A stretch of office time an agent was offline. Opened by the status check,
# closed by the next sync (or check) that sees the phone, or at the end of the
# office day, so it never spans two office days.
class AgentOfflineEpisode(Base):
    __tablename__ = "agent_offline_episodes"

    id = Column(UUID(as_uuid=False), primary_key=True, default=new_uuid)
    agent_id = Column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=False)  # last seen when it went offline
    detected_at = Column(DateTime(timezone=True), nullable=False)  # the check that opened it
    ended_at = Column(DateTime(timezone=True))
    duration_minutes = Column(Integer)  # office minutes only; set when closed

    __table_args__ = (
        # At most one open episode per agent; also the index the sync path's close uses.
        Index("uq_agent_offline_episodes_open", "agent_id", unique=True,
              postgresql_where=text("ended_at IS NULL")),
        Index("ix_agent_offline_episodes_agent_detected", "agent_id", "detected_at"),
    )


# An in-dashboard alert. Created only through alert_service.create_alert (which
# calls notify()), resolved automatically when its cause goes away.
class Alert(Base):
    __tablename__ = "alerts"

    id = Column(UUID(as_uuid=False), primary_key=True, default=new_uuid)
    agent_id = Column(UUID(as_uuid=False), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    type = Column(String, nullable=False)
    severity = Column(String, nullable=False)
    title = Column(String, nullable=False)
    detail = Column(String)
    # The offline episode behind an agent_offline / agent_offline_long alert.
    episode_id = Column(UUID(as_uuid=False),
                        ForeignKey("agent_offline_episodes.id", ondelete="SET NULL"))
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    resolved_at = Column(DateTime(timezone=True))
    read_at = Column(DateTime(timezone=True))

    __table_args__ = (
        # Never two open alerts of the same type for the same agent.
        Index("uq_alerts_agent_type_open", "agent_id", "type", unique=True,
              postgresql_where=text("resolved_at IS NULL")),
        Index("ix_alerts_created_at", "created_at"),
        CheckConstraint(_in("type", ALERT_TYPES), name="ck_alerts_type"),
        CheckConstraint(_in("severity", ALERT_SEVERITIES), name="ck_alerts_severity"),
    )
