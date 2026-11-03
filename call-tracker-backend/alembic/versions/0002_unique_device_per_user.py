"""One device per user: unique constraint on devices.user_id.

upsert_device already reuses a user's device row, but two requests pairing the
same agent at once could each insert one. This makes the database refuse the
second insert; upsert_device catches that and reuses the winner's row.

Production was checked for duplicate user_id rows before this was written (none).

Revision ID: 0002_unique_device_per_user
Revises: 0001_baseline
Create Date: 2026-11-03
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0002_unique_device_per_user"
down_revision: Union[str, Sequence[str], None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint("uq_devices_user_id", "devices", ["user_id"])


def downgrade() -> None:
    op.drop_constraint("uq_devices_user_id", "devices", type_="unique")
