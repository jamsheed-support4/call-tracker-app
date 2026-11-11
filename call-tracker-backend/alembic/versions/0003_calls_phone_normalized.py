"""calls.phone_normalized: the customer's number in E.164, indexed, backfilled.

The integration API matches a lead's number against calls however either side
wrote it ("09995817432", "+91 99958 17432", ...). New calls get it in
/calls/batch (call_service); this migration fills it for the calls already
stored. Numbers that aren't valid stay NULL.

The backfill normalises each distinct phone_number once and updates in chunks.
Its normalisation is a frozen copy of app.core.phone.normalize_phone as it was
when this was written, so the migration does the same thing whatever later
happens to the app code.

Revision ID: 0003_calls_phone_normalized
Revises: 0002_one_active_device_per_user
Create Date: 2026-11-11
"""
from typing import Optional, Sequence, Union

from alembic import op
import phonenumbers
import sqlalchemy as sa

revision: str = "0003_calls_phone_normalized"
down_revision: Union[str, Sequence[str], None] = "0002_one_active_device_per_user"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CHUNK = 1000


def _normalize(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    try:
        number = phonenumbers.parse(raw, "IN")
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(number):
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def _backfill(conn) -> None:
    raws = conn.execute(sa.text(
        "SELECT DISTINCT phone_number FROM calls "
        "WHERE phone_number IS NOT NULL AND phone_normalized IS NULL"
    )).scalars().all()
    pairs = [(raw, norm) for raw in raws if (norm := _normalize(raw)) is not None]
    for start in range(0, len(pairs), CHUNK):
        chunk = pairs[start:start + CHUNK]
        params = {}
        rows = []
        for i, (raw, norm) in enumerate(chunk):
            params[f"r{i}"], params[f"n{i}"] = raw, norm
            rows.append(f"(CAST(:r{i} AS varchar), CAST(:n{i} AS varchar))")
        conn.execute(sa.text(
            "UPDATE calls SET phone_normalized = v.norm "
            f"FROM (VALUES {', '.join(rows)}) AS v(raw, norm) "
            "WHERE calls.phone_number = v.raw AND calls.phone_normalized IS NULL"
        ), params)


def upgrade() -> None:
    op.add_column("calls", sa.Column("phone_normalized", sa.String(), nullable=True))
    op.create_index("ix_calls_phone_normalized", "calls", ["phone_normalized"])
    _backfill(op.get_bind())


def downgrade() -> None:
    op.drop_index("ix_calls_phone_normalized", table_name="calls")
    op.drop_column("calls", "phone_normalized")
