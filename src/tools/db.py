"""SQLAlchemy table definitions and engine factory.

Postgres in production (JSONB). Tests may run on SQLite, so JSON columns use a variant.
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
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
