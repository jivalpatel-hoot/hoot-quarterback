"""SQLAlchemy table definitions and engine factory.

Postgres in production (JSONB). Tests may run on SQLite, so JSON columns use a variant.
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Engine,
    MetaData,
    String,
    Table,
    create_engine,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.pool import StaticPool

JSONType = JSON().with_variant(JSONB(), "postgresql")

metadata = MetaData()

twins = Table(
    "twins",
    metadata,
    Column("patient_id", String(128), primary_key=True),
    Column("account_id", String(128), nullable=False, index=True),
    Column("stage", String(32), nullable=False, index=True),
    Column("timer_at", DateTime(timezone=True), nullable=True, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, index=True),
    Column("data", JSONType, nullable=False),
)


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        return create_engine(
            url, connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True
        )
    return create_engine(url, pool_pre_ping=True, future=True)


decision_log = Table(
    "decision_log",
    metadata,
    Column("decision_id", String(64), primary_key=True),
    Column("patient_id", String(128), nullable=False, index=True),
    Column("account_id", String(128), nullable=False, index=True),
    Column("signal_id", String(256), nullable=False),
    Column("signal_kind", String(32), nullable=False),
    Column("move", String(16), nullable=False),
    Column("outcome", String(32), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, index=True),
    Column("data", JSONType, nullable=False),
)

escalations = Table(
    "escalations",
    metadata,
    Column("escalation_id", String(64), primary_key=True),
    Column("patient_id", String(128), nullable=False, index=True),
    Column("account_id", String(128), nullable=False, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("resolved_at", DateTime(timezone=True), nullable=True, index=True),
    Column("data", JSONType, nullable=False),
)

learning_records = Table(
    "learning_records",
    metadata,
    Column("record_id", String(64), primary_key=True),
    Column("patient_id", String(128), nullable=False, index=True),
    Column("account_id", String(128), nullable=False, index=True),
    Column("kind", String(16), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, index=True),
    Column("data", JSONType, nullable=False),
)

render_cache = Table(
    "render_cache",
    metadata,
    Column("cache_key", String(64), primary_key=True),
    Column("synthesia_video_id", String(128), nullable=True),
    Column("hoot_video_ref", String(128), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

variant_cache = Table(
    "variant_cache",
    metadata,
    Column("variant_key", String(256), primary_key=True),
    Column("doctor_id", String(128), nullable=False, index=True),
    Column("moment", String(64), nullable=False),
    Column("language", String(16), nullable=False),
    Column("hoot_video_ref", String(128), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("data", JSONType, nullable=False),
)

account_settings = Table(
    "account_settings",
    metadata,
    Column("account_id", String(128), primary_key=True),
    Column("review_mode", Boolean, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("updated_by", String(128), nullable=False),
)

review_queue = Table(
    "review_queue",
    metadata,
    Column("item_id", String(64), primary_key=True),
    Column("patient_id", String(128), nullable=False, index=True),
    Column("account_id", String(128), nullable=False, index=True),
    Column("status", String(32), nullable=False, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("decided_at", DateTime(timezone=True), nullable=True),
    Column("data", JSONType, nullable=False),
)
