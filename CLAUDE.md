# CLAUDE.md

Read this first in every session. It is the contract for this repo.

## 1. Purpose

hoot-quarterback is an autonomous patient journey orchestrator built on the Claude Agent SDK. It runs beside the Hoot patient engagement platform and talks to it only over Hoot's REST API ("Hoot inside"). It never modifies the Hoot platform itself.

The core idea: **one long-running reasoning session per enrolled patient**. That session sleeps until a signal wakes it (an inbound reply, a watch event, a delivery status, an opt out, a timer). On each wake it:

1. loads the patient twin (the single record describing that patient),
2. updates the twin from the signal,
3. consults only the specialist subagents that are relevant,
4. resolves their advice into one brief using the precedence rule below,
5. makes exactly one of the four moves (section 5),
6. saves the twin and logs the decision.

## 2. Non-negotiables

These are never traded off for speed, convenience or a passing test.

- **Nothing reaches a patient without passing the hooks in `src/hooks`.** No code path may call a Hoot send or upload for patient delivery except through the hook pipeline. Dry run and tests are not exceptions to the pipeline; they only stub the final Hoot call.
- **Every outbound action is logged with provenance**: which agents recommended it, which approved claim ids it used, and which hooks approved it.
- **PHI never goes to logs or to any third party except Hoot, Synthesia and Anthropic.** Log ids (patient_id, account_id, journey_id), never names, phone numbers, message bodies, diagnoses, drugs or lab values. Do not add other third party services (analytics, error trackers, etc.) that could receive PHI without an explicit decision.
- **No em dashes or en dashes in any patient-facing text.** Use colons instead. This applies to scripts, messages, templates, prompts that generate patient text, and fixtures.
- **Specialist agents advise; they never contact the patient.** Only the production and dialogue agents (Studio, Conversation, speaking as the doctor twin) produce patient-facing content, and even they send only through the hooks.

## 3. Precedence rule for agent disagreement

When specialist agents disagree, resolve in this order:

1. **Safety and consent veto everything.** If either says no, the answer is no.
2. **Clinical overrides content.** Clinical accuracy beats any framing, tone or persuasion choice.
3. **Emotional can slow or pause.** It may delay, soften, or turn a send into a wait, overriding Behavioral (and Practice growth, later). It cannot force a send.
4. **Behavioral, financial and the rest fill in substance.** They shape the hook, framing, size of the ask, and cost messaging within the bounds set above.

## 4. Coding conventions

- Python 3.12, dependencies managed with `uv`.
- Type hints everywhere.
- Pydantic models for all state (twin, signals, recommendations, briefs, actions, logs).
- pytest for tests. Tests must not call real Hoot, Synthesia or Anthropic APIs; mock them.
- ruff for lint and format. `make lint` and `make test` must be clean before every commit.
- No secrets in code. Configuration comes from `.env` (see `.env.example`).

Layout:

- `src/quarterback/`: orchestrator, patient twin, decision loop
- `src/agents/`: one module per specialist agent
- `src/tools/`: Hoot API client, Synthesia client, state store
- `src/hooks/`: guardrails that run before every outbound action
- `src/webhooks/`: FastAPI app that receives events from Hoot
- `src/audit/`: audit API, dashboard, review mode
- `src/content/`: per-account config, claim libraries, doctor profiles (yaml)
- `migrations/`: Alembic; every table change needs a migration (a test checks they match)
- `tests/`, `docs/`

Make targets: `install`, `test`, `test-pg`, `lint`, `run-webhooks`, `db-migrate`,
`render-test`, `replay`, `review-mode`.

## 5. The four moves

Every wake ends in exactly one move:

- **send**: deliver a message or video to the patient through Hoot (after the hooks).
- **wait**: do nothing now and set a timer on the twin for the next wake.
- **act**: take a non-messaging action (update journey stage, enroll in a step, request a render, etc.).
- **escalate**: stop automated outreach for this patient and hand off to a human with full context.

## 6. Where to read more

- `docs/VISION.md`: the full target (all fifteen specialists, Doctor twin, open product decisions). This repo builds Phase 1 and 2 only; do not build voice, EHR, benefits, PA or the keep-on-treatment agents unless a prompt asks for them.
- `docs/ARCHITECTURE.md`: the wake cycle and hook order. `docs/RUNBOOK.md`: operating it.

## 7. Integration assumptions

The Hoot and Synthesia request shapes were written before their docs were available. Each
assumption is tagged in code: `grep -rn "HOOT-API-ASSUMPTION\|SYNTHESIA-API-ASSUMPTION" src`.
Reconcile those against the real docs before production, and update the fixtures in
`tests/fixtures/hoot_events/` to match.
