"""One active device per user: devices.deactivated_at + a partial unique index.

Every /devices/connect now creates a new device row and deactivates the user's
previous one (deactivated_at = when it was replaced), instead of reusing one
row per user. Calls are unique on (device_id, client_call_id), so a reused row
let a new or reset phone's calls collide with the old phone's and be dropped.
Old rows stay, so their calls keep pointing at them.

uq_devices_user_active allows at most one row per user with deactivated_at
NULL. Existing rows all become active; production had at most one device row
per user when this was written (scripts/sql/s2_detect.sql, query 0). Should a
user have several (e.g. after a downgrade), all but one are deactivated.

Replaces the earlier, never-deployed 0002_unique_device_per_user (a plain
unique constraint on devices.user_id).

Revision ID: 0002_one_active_device_per_user
Revises: 0001_baseline
Create Date: 2026-11-05
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_one_active_device_per_user"
down_revision: Union[str, Sequence[str], None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True))
    # A user with several rows (only after a downgrade; production has at most
    # one) keeps one active: their current_device_id row, else the newest.
    op.execute("""
        WITH ranked AS (
            SELECT d.id, row_number() OVER (
                PARTITION BY d.user_id
                ORDER BY (d.id = u.current_device_id) DESC NULLS LAST,
                         d.registered_at DESC NULLS LAST, d.id DESC
            ) AS rn
            FROM devices d JOIN users u ON u.id = d.user_id
        )
        UPDATE devices SET deactivated_at = now()
        FROM ranked WHERE devices.id = ranked.id AND ranked.rn > 1
    """)
    op.create_index(
        "uq_devices_user_active", "devices", ["user_id"], unique=True,
        postgresql_where=sa.text("deactivated_at IS NULL"),
    )


def downgrade() -> None:
    # Deactivated rows are kept (they still own calls); 0001 has no per-user limit.
    op.drop_index("uq_devices_user_active", table_name="devices")
    op.drop_column("devices", "deactivated_at")
