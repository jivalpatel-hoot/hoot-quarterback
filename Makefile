.PHONY: install test test-pg lint run-webhooks db-migrate

TEST_DATABASE_URL ?= postgresql+psycopg://quarterback:quarterback@localhost:5432/quarterback_test

install:
	uv sync

# Store tests use SQLite by default; test-pg runs the same suite against Postgres.
test:
	uv run pytest

test-pg:
	TEST_DATABASE_URL=$(TEST_DATABASE_URL) uv run pytest

lint:
	uv run ruff check src tests migrations
	uv run ruff format --check src tests migrations

run-webhooks:
	uv run uvicorn webhooks.app:app --app-dir src --port 8000

db-migrate:
	uv run alembic upgrade head
