"""Create twins table.

Revision ID: 0001
Revises:
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from tools.db import JSONType

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "twins",
        sa.Column("patient_id", sa.String(128), primary_key=True),
        sa.Column("account_id", sa.String(128), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("timer_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data", JSONType, nullable=False),
    )
    op.create_index("ix_twins_account_id", "twins", ["account_id"])
    op.create_index("ix_twins_stage", "twins", ["stage"])
    op.create_index("ix_twins_timer_at", "twins", ["timer_at"])
    op.create_index("ix_twins_updated_at", "twins", ["updated_at"])


def downgrade() -> None:
    op.drop_table("twins")
