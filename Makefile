.PHONY: install test test-pg lint run-webhooks db-migrate render-test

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

# Write a Studio script for one patient in dry_run and print it. Needs ANTHROPIC_API_KEY.
render-test:
	@test -n "$(PATIENT_ID)" || (echo "usage: make render-test PATIENT_ID=..." && exit 2)
	uv run python -m quarterback.cli render-test --patient-id $(PATIENT_ID)
