"""Agent status checks, offline episodes and alerts.

- agent_status_checks: one row per agent per office-hours 30-minute slot
  (unique agent_id + slot_at), status online / offline / never_synced.
  Rows older than STATUS_CHECK_RETENTION_DAYS (90) are deleted by the job.
- agent_offline_episodes: office-time stretches an agent was offline. At most
  one open (ended_at IS NULL) per agent, by a partial unique index.
- alerts: in-dashboard alerts. At most one open (resolved_at IS NULL) per
  agent and type, by a partial unique index.

New tables only: nothing existing is touched. agent_id cascades on delete, so
deleting an agent (only allowed with zero calls) keeps working.

Revision ID: 0005_agent_status_and_alerts
Revises: 0004_calls_channel
Create Date: 2026-11-17
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0005_agent_status_and_alerts"
down_revision: Union[str, Sequence[str], None] = "0004_calls_channel"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=False)


def TS():
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "agent_status_checks",
        sa.Column("id", UUID, nullable=False),
        sa.Column("agent_id", UUID, nullable=False),
        sa.Column("slot_at", TS(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("last_seen_at", TS(), nullable=True),
        sa.Column("created_at", TS(), nullable=False),
        sa.CheckConstraint("status IN ('online', 'offline', 'never_synced')",
                           name="ck_agent_status_checks_status"),
        sa.ForeignKeyConstraint(["agent_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_id", "slot_at", name="uq_agent_status_checks_agent_slot"),
    )
    op.create_index("ix_agent_status_checks_slot_at", "agent_status_checks", ["slot_at"])

    op.create_table(
        "agent_offline_episodes",
        sa.Column("id", UUID, nullable=False),
        sa.Column("agent_id", UUID, nullable=False),
        sa.Column("started_at", TS(), nullable=False),
        sa.Column("detected_at", TS(), nullable=False),
        sa.Column("ended_at", TS(), nullable=True),
        sa.Column("duration_minutes", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["agent_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_agent_offline_episodes_open", "agent_offline_episodes", ["agent_id"],
                    unique=True, postgresql_where=sa.text("ended_at IS NULL"))
    op.create_index("ix_agent_offline_episodes_agent_detected", "agent_offline_episodes",
                    ["agent_id", "detected_at"])

    op.create_table(
        "alerts",
        sa.Column("id", UUID, nullable=False),
        sa.Column("agent_id", UUID, nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("severity", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("detail", sa.String(), nullable=True),
        sa.Column("episode_id", UUID, nullable=True),
        sa.Column("created_at", TS(), nullable=False),
        sa.Column("resolved_at", TS(), nullable=True),
        sa.Column("read_at", TS(), nullable=True),
        sa.CheckConstraint(
            "type IN ('agent_offline', 'agent_offline_long', 'frequent_offline', 'never_synced')",
            name="ck_alerts_type"),
        sa.CheckConstraint("severity IN ('high', 'medium', 'low')", name="ck_alerts_severity"),
        sa.ForeignKeyConstraint(["agent_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["episode_id"], ["agent_offline_episodes.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_alerts_agent_type_open", "alerts", ["agent_id", "type"],
                    unique=True, postgresql_where=sa.text("resolved_at IS NULL"))
    op.create_index("ix_alerts_created_at", "alerts", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_alerts_created_at", table_name="alerts")
    op.drop_index("uq_alerts_agent_type_open", table_name="alerts")
    op.drop_table("alerts")
    op.drop_index("ix_agent_offline_episodes_agent_detected", table_name="agent_offline_episodes")
    op.drop_index("uq_agent_offline_episodes_open", table_name="agent_offline_episodes")
    op.drop_table("agent_offline_episodes")
    op.drop_index("ix_agent_status_checks_slot_at", table_name="agent_status_checks")
    op.drop_table("agent_status_checks")
