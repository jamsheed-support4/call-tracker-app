"""WhatsApp calls: calls.channel / source / client_key, devices.recording_sources.

- calls.channel: 'phone' or 'whatsapp', NOT NULL, default 'phone', indexed.
  Every existing row becomes 'phone'. The default is a constant, so Postgres
  adds the column without rewriting the table.
- calls.source: how a WhatsApp call record was created ('notification' or
  'cube'); NULL for phone calls.
- calls.client_key: the app's own id for a WhatsApp call (it has no call-log
  id). Unique per device (uq_device_client_key); NULL for phone calls, and
  Postgres lets any number of NULLs share a device. The server also sets
  client_call_id = 'wa:' || client_key, so uq_device_call, the resend guard and
  uploads by client_call_id keep working unchanged.
- devices.recording_sources: JSONB from the heartbeat ({phone_calls,
  whatsapp_tracking, whatsapp_recording, notification_access}); NULL until a
  phone reports it.

calls.contact_name and calls.phone_number already exist and are nullable.

Revision ID: 0004_calls_channel
Revises: 0003_calls_phone_normalized
Create Date: 2026-11-12
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0004_calls_channel"
down_revision: Union[str, Sequence[str], None] = "0003_calls_phone_normalized"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("calls", sa.Column("channel", sa.String(), server_default="phone", nullable=False))
    op.add_column("calls", sa.Column("source", sa.String(), nullable=True))
    op.add_column("calls", sa.Column("client_key", sa.String(), nullable=True))
    op.create_check_constraint("ck_calls_channel", "calls", "channel IN ('phone', 'whatsapp')")
    op.create_check_constraint(
        "ck_calls_source", "calls", "source IS NULL OR source IN ('notification', 'cube')")
    op.create_unique_constraint("uq_device_client_key", "calls", ["device_id", "client_key"])
    op.create_index("ix_calls_channel", "calls", ["channel"])
    op.add_column("devices", sa.Column(
        "recording_sources", postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    # Dropping the columns loses which calls were WhatsApp; their rows stay.
    op.drop_column("devices", "recording_sources")
    op.drop_index("ix_calls_channel", table_name="calls")
    op.drop_constraint("uq_device_client_key", "calls", type_="unique")
    op.drop_constraint("ck_calls_source", "calls", type_="check")
    op.drop_constraint("ck_calls_channel", "calls", type_="check")
    op.drop_column("calls", "client_key")
    op.drop_column("calls", "source")
    op.drop_column("calls", "channel")
