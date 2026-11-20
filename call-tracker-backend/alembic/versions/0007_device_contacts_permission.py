"""devices.contacts_permission: whether the app may read contacts.

Reported by app v1.3.3+ in /sync/heartbeat. Nullable boolean: NULL = never
reported (older app versions), shown as "Unknown (old app)". Existing rows
stay NULL.

Revision ID: 0007_device_contacts_permission
Revises: 0006_call_key_aliases
Create Date: 2026-11-20
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_device_contacts_permission"
down_revision: Union[str, Sequence[str], None] = "0006_call_key_aliases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("contacts_permission", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("devices", "contacts_permission")
