# hoot-quarterback

Autonomous patient journey orchestrator built on the Claude Agent SDK. Runs beside the Hoot patient engagement platform and talks to it over its REST API. It never modifies Hoot itself.

Read `CLAUDE.md` before working in this repo.

## Quick start

```bash
cp .env.example .env   # fill in keys
docker compose up -d   # Postgres 16
make install
make test
make run-webhooks
```
