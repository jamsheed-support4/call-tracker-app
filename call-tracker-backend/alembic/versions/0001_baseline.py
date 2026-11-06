"""Baseline: the production schema as it was before Alembic.

Written by hand to match prod_schema.sql exactly, including column order and
constraint/index names (production grew by ALTER TABLE, so its column order
differs from what create_all would produce). No server defaults: every default
lives in the models (Python-side).

Revision ID: 0001_baseline
Revises:
Create Date: 2026-11-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_baseline"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=False)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", UUID, nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("password_hash", sa.String(), nullable=True),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", TS, nullable=True),
        sa.Column("current_device_id", UUID, nullable=True),
        sa.Column("connect_code", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="users_pkey"),
        sa.UniqueConstraint("email", name="users_email_key"),
    )
    op.create_index("uq_users_connect_code", "users", ["connect_code"], unique=True)

    op.create_table(
        "devices",
        sa.Column("id", UUID, nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("brand", sa.String(), nullable=True),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("android_version", sa.String(), nullable=True),
        sa.Column("app_version", sa.String(), nullable=True),
        sa.Column("tracked_sim_id", sa.String(), nullable=True),
        sa.Column("recording_folder", sa.String(), nullable=True),
        sa.Column("last_synced_at", TS, nullable=True),
        sa.Column("registered_at", TS, nullable=True),
        sa.Column("session_token", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="devices_pkey"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="devices_user_id_fkey"),
    )

    op.create_table(
        "calls",
        sa.Column("id", UUID, nullable=False),
        sa.Column("device_id", UUID, nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("client_call_id", sa.String(), nullable=False),
        sa.Column("phone_number", sa.String(), nullable=True),
        sa.Column("contact_name", sa.String(), nullable=True),
        sa.Column("direction", sa.String(), nullable=True),
        sa.Column("started_at", TS, nullable=True),
        sa.Column("duration_sec", sa.Integer(), nullable=True),
        sa.Column("recording_status", sa.String(), nullable=True),
        sa.Column("created_at", TS, nullable=True),
        sa.PrimaryKeyConstraint("id", name="calls_pkey"),
        sa.UniqueConstraint("device_id", "client_call_id", name="uq_device_call"),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"], name="calls_device_id_fkey"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="calls_user_id_fkey"),
    )
    op.create_index("ix_calls_started", "calls", ["started_at"])
    op.create_index("ix_calls_user_started", "calls", ["user_id", "started_at"])

    op.create_table(
        "recordings",
        sa.Column("id", UUID, nullable=False),
        sa.Column("call_id", UUID, nullable=False),
        sa.Column("storage_key", sa.String(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("mime_type", sa.String(), nullable=True),
        sa.Column("uploaded_at", TS, nullable=True),
        sa.PrimaryKeyConstraint("id", name="recordings_pkey"),
        sa.UniqueConstraint("call_id", name="recordings_call_id_key"),
        sa.ForeignKeyConstraint(["call_id"], ["calls.id"], name="recordings_call_id_fkey"),
    )


def downgrade() -> None:
    op.drop_table("recordings")
    op.drop_index("ix_calls_user_started", table_name="calls")
    op.drop_index("ix_calls_started", table_name="calls")
    op.drop_table("calls")
    op.drop_table("devices")
    op.drop_index("uq_users_connect_code", table_name="users")
    op.drop_table("users")
