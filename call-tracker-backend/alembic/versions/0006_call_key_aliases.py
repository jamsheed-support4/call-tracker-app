"""call_key_aliases: Cube-only WhatsApp calls merged into their notification call.

One row per merged-away Cube call: (device_id, client_key) -> the kept call.
/calls/batch skips a resend of that key and /recordings/upload attaches a
recording sent under it to the kept call (old app versions only know that key).

New table only: nothing existing is touched. call_id cascades on delete.

Revision ID: 0006_call_key_aliases
Revises: 0005_agent_status_and_alerts
Create Date: 2026-11-20
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0006_call_key_aliases"
down_revision: Union[str, Sequence[str], None] = "0005_agent_status_and_alerts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=False)


def upgrade() -> None:
    op.create_table(
        "call_key_aliases",
        sa.Column("id", UUID, nullable=False),
        sa.Column("device_id", UUID, nullable=False),
        sa.Column("client_key", sa.String(), nullable=False),
        sa.Column("call_id", UUID, nullable=False),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("merged_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("merged_duration_sec", sa.Integer(), nullable=True),
        sa.Column("merged_contact_name", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["call_id"], ["calls.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("device_id", "client_key", name="uq_call_key_aliases_device_key"),
    )
    op.create_index("ix_call_key_aliases_call_id", "call_key_aliases", ["call_id"])


def downgrade() -> None:
    op.drop_index("ix_call_key_aliases_call_id", table_name="call_key_aliases")
    op.drop_table("call_key_aliases")
