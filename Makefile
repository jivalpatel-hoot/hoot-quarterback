.PHONY: install test test-pg lint run-webhooks db-migrate render-test replay review-mode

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

# Replay one patient's recorded signals in dry_run against a scratch database.
replay:
	@test -n "$(PATIENT_ID)" || (echo "usage: make replay PATIENT_ID=..." && exit 2)
	uv run python -m quarterback.cli replay --patient-id $(PATIENT_ID)

# Show or set review mode: make review-mode ACCOUNT_ID=example [SET=on|off]
review-mode:
	@test -n "$(ACCOUNT_ID)" || (echo "usage: make review-mode ACCOUNT_ID=... [SET=on|off]" && exit 2)
	uv run python -m quarterback.cli review-mode --account-id $(ACCOUNT_ID) $(if $(SET),--set $(SET),)
