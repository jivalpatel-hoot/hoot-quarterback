# hoot-quarterback

Autonomous patient journey orchestrator built on the Claude Agent SDK. Runs beside the Hoot
patient engagement platform and talks to it over its REST API. It never modifies Hoot itself.

One reasoning session per enrolled patient wakes on Hoot signals and timers, consults
specialist agents, and makes one move: send, wait, act or escalate. Every outbound action
passes the guardrail hooks. Studio writes and renders personalized doctor videos on
Synthesia. While review mode is on, a person approves every send.

Read `CLAUDE.md` before working in this repo. See `docs/ARCHITECTURE.md` and `docs/RUNBOOK.md`.

## Quick start

```bash
cp .env.example .env   # fill in keys
docker compose up -d   # Postgres 16
make install
make db-migrate
make test
make run-webhooks      # webhooks, worker, timers, dashboard at /audit/ui
```

## Status

Phase 1 and 2: quarterback, patient twin, guardrails, core specialist agents, Studio on
Synthesia, Conversation agent, audit, dashboard and review mode. The Hoot and Synthesia API
shapes are provisional until checked against their docs (see CLAUDE.md section 7).
