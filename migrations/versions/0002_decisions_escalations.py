"""Decision log and escalations.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from tools.db import JSONType

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "decision_log",
        sa.Column("decision_id", sa.String(64), primary_key=True),
        sa.Column("patient_id", sa.String(128), nullable=False),
        sa.Column("account_id", sa.String(128), nullable=False),
        sa.Column("signal_id", sa.String(256), nullable=False),
        sa.Column("signal_kind", sa.String(32), nullable=False),
        sa.Column("move", sa.String(16), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data", JSONType, nullable=False),
    )
    op.create_index("ix_decision_log_patient_id", "decision_log", ["patient_id"])
    op.create_index("ix_decision_log_account_id", "decision_log", ["account_id"])
    op.create_index("ix_decision_log_created_at", "decision_log", ["created_at"])
    op.create_table(
        "escalations",
        sa.Column("escalation_id", sa.String(64), primary_key=True),
        sa.Column("patient_id", sa.String(128), nullable=False),
        sa.Column("account_id", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("data", JSONType, nullable=False),
    )
    op.create_index("ix_escalations_patient_id", "escalations", ["patient_id"])
    op.create_index("ix_escalations_account_id", "escalations", ["account_id"])
    op.create_index("ix_escalations_resolved_at", "escalations", ["resolved_at"])


def downgrade() -> None:
    op.drop_table("escalations")
    op.drop_table("decision_log")
