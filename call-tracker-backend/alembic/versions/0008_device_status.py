"""Device status from /sync/heartbeat (app v1.3.4+).

New nullable columns on devices: app_build, sdk_int, manufacturer,
permissions (JSONB {"<key>": bool}) and device_status_at. app_version,
android_version and model already exist and are reused. Existing rows stay
NULL (= never reported, shown as "Unknown (old app)"); nothing else is touched.

Revision ID: 0008_device_status
Revises: 0007_contacts_perm_is_group
Create Date: 2026-11-21
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0008_device_status"
down_revision: Union[str, Sequence[str], None] = "0007_contacts_perm_is_group"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("devices", sa.Column("app_build", sa.Integer(), nullable=True))
    op.add_column("devices", sa.Column("sdk_int", sa.Integer(), nullable=True))
    op.add_column("devices", sa.Column("manufacturer", sa.String(), nullable=True))
    op.add_column("devices", sa.Column("permissions", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("devices", sa.Column("device_status_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("devices", "device_status_at")
    op.drop_column("devices", "permissions")
    op.drop_column("devices", "manufacturer")
    op.drop_column("devices", "sdk_int")
    op.drop_column("devices", "app_build")
