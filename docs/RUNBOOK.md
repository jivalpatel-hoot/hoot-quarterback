# Runbook

Day-to-day operation of hoot-quarterback. Read CLAUDE.md for the rules and
docs/ARCHITECTURE.md for how the pieces fit.

## Run it

```bash
cp .env.example .env          # fill in keys; never commit .env
docker compose up -d          # Postgres 16
make install
make db-migrate
make run-webhooks             # webhook receiver, decision worker, timer loop, dashboard
```

The dashboard is at `/audit/ui`. It shows PHI, so it stays off (HTTP 503) until
`AUDIT_USERNAME` and `AUDIT_PASSWORD` are set. In production, also put it behind the practice's
VPN or SSO proxy.

Register the webhook with Hoot once per environment. The receiver URL is
`https://<host>/hoot/events`, and the shared secret goes in `HOOT_WEBHOOK_SECRET`.

Useful switches in `.env`:

| Setting | Effect |
|---|---|
| `QB_DRY_RUN=true` | Everything runs except the final Hoot send call |
| `QB_PREDICTOR=heuristic` | No per-patient Agent SDK session; heuristic drop-off prediction |
| `QB_MODEL` / `QB_SAFETY_MODEL` | Models for specialists and writers / for claims and hard-stop checks |
| `QB_SEND_CAP_PER_WEEK` | Default weekly cap; an account yaml can override it |

## Enroll a patient

Patients are enrolled in Hoot, not here. When Hoot enrolls a patient it sends a
`patient.enrolled` webhook. The quarterback creates the twin from that event and sends the
welcome (held for review while review mode is on).

The enrollment event must carry: `account_id`, `journey_id`, `doctor_id`, `first_name`,
`language`, `channel_preference`, `decision_maker`, the opt-ins (`sms_opted_in`,
`rcs_opted_in`, `email_opted_in`) and `timezone`. The fixture
`tests/fixtures/hoot_events/enrollment.json` shows the expected shape.

Before enrolling the first patient on a new account, check that these exist:
`src/content/accounts/<account_id>.yaml`, `src/content/claims/<account_id>.yaml` and
`src/content/doctors/<doctor_id>.yaml`.

## Onboard a new doctor

1. Get the doctor's avatar approved in Synthesia and note its avatar id.
2. Create `src/content/doctors/<doctor_id>.yaml`:
   ```yaml
   name: Dr. First Last
   specialty: Pediatric optometry
   practice_name: Practice Name
   speaking_style:
     - warm and direct, gets to the point in the first sentence
     - everyday words, short sentences
   avatar_id: <synthesia avatar id>
   languages: [en]
   ```
   No em or en dashes anywhere in this file. Use colons. (`make test` enforces this.)
3. Deploy, then pre-render the common moments (welcome, cost, first dose reminder) using any
   enrolled patient of that doctor:
   ```bash
   uv run python -m quarterback.cli prerender --patient-id <patient_id>
   ```
4. Check a personalized script without rendering: `make render-test PATIENT_ID=<patient_id>`.
5. Keep review mode on for the first 90 days of a new doctor.

## Load or update a claim library

1. Get the MLR-approved claims as text.
2. Write `src/content/claims/<account_id>.yaml`:
   ```yaml
   version: "2027-01-approved"      # bump on every change
   therapy_name: Brandname
   claims:
     - id: BR-001
       text: "Exact approved wording."
       required_safety_info: "Exact required safety text, or null."
       allowed_contexts: [education, reply]   # any, education, welcome, cost, reply,
                                              # onboarding, first_dose_reminder
   ```
3. Put diagnosis and drug names in the account yaml's `phi_terms` so they stay out of SMS and RCS.
4. Run `make test` (it checks the file for dashes) and deploy.
5. Bumping `version` invalidates the pre-rendered variants for that account. Re-run `prerender`.

Claims are checked on every send. Any statement that does not map to a claim allowed in that
context is blocked. Required safety info is appended if a message leaves it out.

## Turn review mode on or off

Review mode holds every outbound message in the review queue until a person approves it.
Approval runs all guardrails again on the final text, including any edits. The safe holding
message sent after a hard stop is pre-approved text and is not held.

The default comes from `review_mode:` in the account yaml. The dashboard or the CLI overrides
it per account:

- Dashboard: Patients page, Review mode table, the Turn on / Turn off button.
- CLI:
  ```bash
  make review-mode ACCOUNT_ID=example            # show
  make review-mode ACCOUNT_ID=example SET=off    # set
  ```

To work the queue, go to `/audit/ui/review`. Read the message (and the video script), edit the
text if needed, then click Approve and send, or Reject with a note. If an approved message is
blocked by a hook, it shows as `blocked` with the reason, and nothing is sent.

## When an escalation fires

An escalation fires when a patient's message mentions a clinical question, distress, an
adverse event, a complaint, or asks for a person (including replying TEAM). It also fires when
the specialists flag that a human is needed.

What happens automatically:
- The patient gets the account's safe holding message.
- All other automated outreach to that patient stops.
- The notifier fires. Today it logs ids and roles only; connect it to paging or email in
  `quarterback/notifier.py`.

What a person does:
1. Open `/audit/ui/escalations`. Each card has the route-to role and a handoff note with the
   patient's exact words and recent history.
2. Handle it: call the patient, file the adverse event per the pharmacovigilance SOP, and so on.
3. Click Resolve and resume journey, with a short note. Or use the CLI:
   ```bash
   uv run python -m quarterback.cli resolve --escalation-id <id> --by <name> --note "..."
   ```
   The patient returns to the stage they were in, and the quarterback wakes within five minutes.

Adverse events must also go through the account's pharmacovigilance process. This system
records them but does not file them.

## Replay a patient's signals for debugging

Every decision stores the signal that caused it. To replay one patient's history through a
fresh orchestrator in dry run:

```bash
make replay PATIENT_ID=<patient_id>
```

Replay uses a scratch in-memory database, so the real twin and logs are not touched, and it
never calls Hoot. It does make live model calls, so the results can differ from the original
run. Each line prints the original move and outcome next to the replayed one.

To look at what actually happened, open `/audit/ui/patients/<patient_id>`. It shows every
touch and decision with agents, recommendations, the brief, hook results and the exact text.

## MLR export

`GET /audit/accounts/<account_id>/provenance.csv` returns every decision with the message text,
the claims used, the agents that recommended it, and the hooks that approved it. The file
contains PHI. Handle it under the account's data agreement.

## Logs and PHI

Logs carry ids only (patient, account, signal, escalation, action), plus hook and agent names.
Never add message bodies, names or clinical details to a log line. If you need the details,
read them in the dashboard.
