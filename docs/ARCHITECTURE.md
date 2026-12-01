# Architecture

hoot-quarterback runs beside the Hoot platform and talks to it only over Hoot's REST API. It
never modifies Hoot. One reasoning session per enrolled patient sleeps until a signal wakes it,
decides one move, and goes back to sleep.

## Components

```mermaid
flowchart LR
    Hoot[(Hoot platform)] -- signed webhooks --> WH[webhooks/app.py<br/>POST /hoot/events]
    WH -- Signal --> Q[[signal queue]]
    T[timers.py<br/>every minute] -- timer Signal --> Q
    Q --> W[worker.py<br/>concurrent wakes,<br/>per-patient order]
    W --> O[quarterback/orchestrator.py]
    O <--> DB[(Postgres<br/>twins, decision_log,<br/>escalations, review_queue,<br/>caches, learning)]
    O --> S[Agent SDK session<br/>per patient: predict]
    O --> A[specialist agents<br/>advise only]
    O --> C[composers<br/>MessageWriter, Conversation, Studio]
    C --> SY[(Synthesia)]
    O --> H{{hooks pipeline}}
    H --> R{review mode?}
    R -- on --> RQ[review queue<br/>dashboard approve]
    R -- off --> D[dispatch.py] --> Hoot
    RQ -- approve: hooks again --> D
    Audit[audit/ API + dashboard] --> DB
```

Only Hoot, Synthesia and Anthropic ever receive PHI.

## The wake cycle

Every wake ends in exactly one move: send, wait, act, escalate.

```mermaid
flowchart TD
    sig[Signal: reply, watch_event, delivery_status,<br/>enrollment, opt_out, system, timer] --> load[1. Load twin<br/>create on enrollment; drop duplicates]
    load --> upd[2. Update twin from signal<br/>touch, scores, consent, stage]
    upd --> pend{timer for a<br/>deferred send?}
    pend -- yes --> hooks2[run hooks again, dispatch] --> save
    pend -- no --> reply{reply?}
    reply -- yes --> screen[Conversation.screen<br/>hard-stop classifier]
    screen -- triggered --> esc[ESCALATE<br/>handoff note, notifier,<br/>safe holding message]
    screen -- clear --> open
    reply -- no --> open{escalation open?}
    open -- yes --> waitx[WAIT: a person owns this patient]
    open -- no --> pred[3. Predict drop-off<br/>Agent SDK session, resumed per patient]
    pred --> pick[4. Pick agents<br/>score moved over 0.1, plus signal map,<br/>plus consent and escalation]
    pick --> consult[5. Consult in parallel<br/>escalation last, with all flags]
    consult --> resolve[6. Resolve by precedence into a Brief]
    resolve --> move{7. Move}
    move -- escalate --> esc
    move -- wait --> wait[WAIT: set timer on twin]
    move -- act --> act[ACT: consent, stage]
    move -- send --> compose[compose: Conversation for replies,<br/>Studio when video_needed, else MessageWriter]
    compose --> hooks[hooks pipeline]
    hooks -- blocked by claims or PHI --> compose
    hooks -- hard stop --> esc
    hooks -- other block --> wait
    hooks -- allowed --> where{review mode / quiet hours?}
    where -- review --> held[held for review]
    where -- deferred --> defer[store pending action, timer]
    where -- now --> send[SEND via Hoot<br/>dry_run skips the call]
    esc --> save
    wait --> save
    waitx --> save
    act --> save
    held --> save
    defer --> save
    send --> save[8. Save twin, write DecisionLog row,<br/>learning recorder]
```

Precedence (CLAUDE.md section 3): safety and consent veto everything; clinical overrides
content; emotional can slow or pause; behavioral, financial and the rest fill in substance.

## Hook order

Every outbound action passes these in order. The first Block stops everything.

```
ProposedAction
  |
  1. hard_stop_hook    clinical question, distress, adverse event, complaint, human request
  |                    (keywords + Claude at threshold 0.3) -> Block + Escalation.
  |                    Also blocks everything but the holding message while an escalation is open.
  2. consent_hook      opted out or channel not consented -> Block.
  |                    Quiet hours -> Modify: send_at moves to the next allowed time.
  3. send_cap_hook     N outbound touches in 7 days (default 4) -> Block.
  4. dash_hook         em and en dashes -> colons (Modify).
  5. claims_hook       every factual statement must map to an approved claim allowed in this
  |                    context; required safety info appended if missing. Fails closed.
  6. phi_channel_hook  no diagnosis, drug or measurement in SMS or RCS unless the account allows.
  7. provenance_hook   always last, never blocks: agents, claims, hooks stamped; touch recorded.
  |
Allowed action -> review queue (review mode) or deferred (quiet hours) or dispatch
```

Approving a held action in the dashboard runs all seven again on the final, possibly edited,
text. The dispatcher refuses any action that does not carry provenance_hook.

## Data

| Table | What |
|---|---|
| twins | One JSONB patient twin per patient, plus indexed patient_id, account_id, stage, timer_at, updated_at. Optimistic locking on updated_at. |
| decision_log | One row per wake: signal, agents, recommendations, prediction, brief, move, hook results, action, outcome. |
| escalations | Every escalation, open and resolved, with the handoff note. |
| review_queue | Actions held while review mode is on, and what the reviewer decided. |
| account_settings | Review mode override per account (the yaml sets the default). |
| render_cache | Hash of (script, avatar) to Hoot video ref, so identical scripts never render twice. |
| variant_cache | Pre-rendered common moments per doctor, language and claim library version. |
| learning_records | Every decision and every outcome, for the learning agent to use later. |

## What is provisional

- **Hoot API:** paths, payloads, event names, the signature scheme and idempotency support
  are assumptions until checked against the Hoot docs. To find them, `grep -rn HOOT-API-ASSUMPTION src`.
- **Synthesia API:** request and response field names. To find them, `grep -rn SYNTHESIA-API-ASSUMPTION src`.
- **Specialist agents:** each has a deterministic baseline plus a Claude refinement. The
  prompts (`src/agents/*.md`) have not been tuned against real conversations yet.
- **Benefits lookup** is a stub interface (`agents/financial.py`). Voice, EHR, prior auth and
  the keep-on-treatment agents are later phases.
