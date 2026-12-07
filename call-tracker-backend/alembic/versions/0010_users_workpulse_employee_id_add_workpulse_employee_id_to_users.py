
"""add workpulse employee id to users

users.workpulse_employee_id holds the company employee code (API field
employee_code). It is unique, and ck_users_workpulse_employee_id_upper keeps
every stored code uppercase, so the plain unique index is also unique
regardless of case. NULL (a standalone agent) passes the check.

Revision ID: 0010_users_workpulse_employee_id
Revises: 0009_whatsapp_audio_privacy
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0010_users_workpulse_employee_id"
down_revision: Union[str, Sequence[str], None] = "0009_whatsapp_audio_privacy"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("workpulse_employee_id", sa.String(length=100), nullable=True),
    )

    op.create_index(
        "uq_users_workpulse_employee_id",
        "users",
        ["workpulse_employee_id"],
        unique=True,
    )

    op.create_check_constraint(
        "ck_users_workpulse_employee_id_upper",
        "users",
        "workpulse_employee_id = upper(workpulse_employee_id)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_users_workpulse_employee_id_upper",
        "users",
        type_="check",
    )

    op.drop_index(
        "uq_users_workpulse_employee_id",
        table_name="users",
    )

    op.drop_column("users", "workpulse_employee_id")
