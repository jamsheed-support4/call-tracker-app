"""WhatsApp audio privacy: recording lengths and trim failures.

New nullable columns on recordings: source_duration_sec (the file as the
phone uploaded it) and stored_duration_sec (what was stored after trimming to
the call), in whole seconds. New nullable column on calls:
recording_trim_failures (uploads that couldn't be trimmed; NULL = none). After
3 the call is marked withheld. Existing rows stay NULL; nothing else is touched.

Revision ID: 0009_whatsapp_audio_privacy
Revises: 0008_device_status
Create Date: 2026-11-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0009_whatsapp_audio_privacy"
down_revision: Union[str, Sequence[str], None] = "0008_device_status"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("recordings", sa.Column("source_duration_sec", sa.Integer(), nullable=True))
    op.add_column("recordings", sa.Column("stored_duration_sec", sa.Integer(), nullable=True))
    op.add_column("calls", sa.Column("recording_trim_failures", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("calls", "recording_trim_failures")
    op.drop_column("recordings", "stored_duration_sec")
    op.drop_column("recordings", "source_duration_sec")
