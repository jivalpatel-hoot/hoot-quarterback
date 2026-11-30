.PHONY: install test lint run-webhooks db-migrate

install:
	uv sync

test:
	uv run pytest

lint:
	uv run ruff check src tests
	uv run ruff format --check src tests

run-webhooks:
	uv run uvicorn webhooks.app:app --app-dir src --reload --port 8000

# Alembic is wired up in Prompt 1; this target is ready for it.
db-migrate:
	@if [ -f alembic.ini ]; then uv run alembic upgrade head; else echo "No alembic.ini yet (added in Prompt 1)"; fi
