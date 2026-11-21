"""devices.contacts_permission and calls.is_group (app v1.3.3).

- devices.contacts_permission: whether the app may read contacts, reported in
  /sync/heartbeat. NULL = never reported (older app versions), shown as
  "Unknown (old app)".
- calls.is_group: WhatsApp group call, sent in /calls/batch. NULL = not
  reported (older app versions, and all phone calls).

Two nullable columns only: existing rows stay NULL, nothing else is touched.

Revision ID: 0007_contacts_perm_is_group
Revises: 0006_call_key_aliases
Create Date: 2026-11-21
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_contacts_perm_is_group"
down_revision: Union[str, Sequence[str], None] = "0006_call_key_aliases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("contacts_permission", sa.Boolean(), nullable=True))
    op.add_column("calls", sa.Column("is_group", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("calls", "is_group")
    op.drop_column("devices", "contacts_permission")
