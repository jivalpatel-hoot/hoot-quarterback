"""Alembic migrations must build exactly the schema the code defines."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from tools.db import metadata

ROOT = Path(__file__).resolve().parents[1]


def test_migrations_match_metadata(tmp_path) -> None:
    url = f"sqlite+pysqlite:///{tmp_path / 'migrated.db'}"
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")

    insp = inspect(create_engine(url))
    migrated = {t: {c["name"] for c in insp.get_columns(t)} for t in insp.get_table_names()}
    migrated.pop("alembic_version")
    expected = {t.name: {c.name for c in t.columns} for t in metadata.sorted_tables}
    assert migrated == expected

    command.downgrade(cfg, "base")
    assert inspect(create_engine(url)).get_table_names() == ["alembic_version"]
