"""Render cache and variant cache for Studio.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from tools.db import JSONType

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "render_cache",
        sa.Column("cache_key", sa.String(64), primary_key=True),
        sa.Column("synthesia_video_id", sa.String(128), nullable=True),
        sa.Column("hoot_video_ref", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "variant_cache",
        sa.Column("variant_key", sa.String(256), primary_key=True),
        sa.Column("doctor_id", sa.String(128), nullable=False),
        sa.Column("moment", sa.String(64), nullable=False),
        sa.Column("language", sa.String(16), nullable=False),
        sa.Column("hoot_video_ref", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data", JSONType, nullable=False),
    )
    op.create_index("ix_variant_cache_doctor_id", "variant_cache", ["doctor_id"])


def downgrade() -> None:
    op.drop_table("variant_cache")
    op.drop_table("render_cache")
