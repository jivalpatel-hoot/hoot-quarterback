"""Learning records.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from tools.db import JSONType

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "learning_records",
        sa.Column("record_id", sa.String(64), primary_key=True),
        sa.Column("patient_id", sa.String(128), nullable=False),
        sa.Column("account_id", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data", JSONType, nullable=False),
    )
    op.create_index("ix_learning_records_patient_id", "learning_records", ["patient_id"])
    op.create_index("ix_learning_records_account_id", "learning_records", ["account_id"])
    op.create_index("ix_learning_records_created_at", "learning_records", ["created_at"])


def downgrade() -> None:
    op.drop_table("learning_records")
