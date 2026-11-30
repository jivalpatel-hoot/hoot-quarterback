# Vision: Hoot 2028 patient concierge

Summary of the "Hoot 2028: one-pager and agent details" doc. This is the target. The build prompts deliver Phase 1 and 2 of it; anything marked *later* is out of scope for now.

## The promise

One autonomous AI concierge runs the whole patient journey for a specialty therapy, across phone, SMS, RCS, email and personalized video, speaking as the patient's own doctor. It replaces the disconnected hub call center, brand website, printed brochure and rushed prescriber follow-up.

Journey stages: Diagnosis, Access (coverage checked, copay enrolled), Starting (first dose, device technique), Staying on (refills, side effects, check-ins), Follow-up (labs, visits, long-term adherence).

## The quarterback

One long-running Claude session per enrolled patient on the agent harness: persistent memory, a tool belt into surrounding systems, hooks that enforce the rules, and subagents it delegates to. It wakes on any signal, or on a timer when a predicted drop is near, never on a fixed schedule. It acts before the predicted drop, not after the silence.

**Decision loop:** sense, predict, consult, decide, produce or act, learn.

- Consults only the agents whose dimension moved, with a specific question and the patient state attached.
- Gets back short structured recommendations: what to address, tone, framing, urgency, flags.
- Resolves disagreement by precedence (see CLAUDE.md).
- Chooses one of four moves: send, wait, act in a system, or escalate to a human.

**Patient twin:** journey stage; everything sent, watched and said with timestamps; a score on every specialist dimension; predicted drop-off probability at each upcoming step; decision maker, language, reading level, channel; doctor, service line or brand, approved content set; consent state, quiet hours, open escalations.

**Guardrails, enforced in code:** HIPAA minimum necessary per channel (SMS vs authenticated link vs call); every outbound word checked against the approved claim set; consent, quiet hours, opt-out and per-patient send caps; hard stop to a human on clinical questions, distress, complaints, adverse events; full audit trail with provenance.

## Specialist agents (advise only, never contact the patient)

Understand the patient (always loaded):

| Agent | Decides |
|---|---|
| Clinical | Next understanding gap and how to explain it for this specific case; flags anything needing a clinician |
| Emotional | Pace and tone; "not interested" vs "terrified"; can pause a day or swap info for reassurance |
| Behavioral | Hook, framing (gain/loss, story/data), commitment device, size of the ask |
| Financial and access | Real out-of-pocket number and the right program (PA, copay, financing *later*) |
| Caregiver and family | Who really decides; whether to open a parallel consented thread |
| Language and culture | Language, reading level, cultural framing |

Keep them on treatment (*later*, loaded once treatment is chosen): Onboarding, Adherence, Safety (absolute veto over momentum messages, AE capture), Coordination.

Account-specific (*later*, one per customer): Regulatory/MLR for pharma, Practice growth for practices.

Always on: Consent and privacy (nothing sends without it), Escalation (which human, full handoff, resumes journey), Learning (population-level outcomes).

## Production and dialogue (the only agents that touch the patient)

- **Doctor twin:** licensed avatar, voice, speaking style, approved content set.
- **Studio:** writes the per-patient script from the brief, clears Regulatory and Safety, renders, uploads to Hoot. Cached variants for common moments.
- **Conversation:** two-way RCS, chat (and voice *later*) in the doctor's voice; every exchange becomes a signal; hands off when Escalation says so.

## Worked example: one wake

1. **Signal:** a parent in a myopia journey watches 40% of the intro video and replies "how much is this?"
2. **Twin update:** Financial score drops, Emotional neutral, predicted drop at "treatment decision" rises.
3. **Consult:** Financial pulls the practice's financing; Behavioral says this parent responds to other parents' stories; Caregiver confirms the parent decides.
4. **Decide:** a 45-second cost-and-value video, story-led, with the lens option the doctor recommended and the real monthly number.
5. **Produce:** Studio writes it with the child's name; Consent clears the channel; Doctor twin renders; Hoot sends by RCS.
6. **Learn:** the watch event and the booking update the twin.

## Open decisions

- **Authority to act vs recommend:** likely tiered by risk, granted per account, widened as outcomes prove out.
- **Who owns the twin** when a patient is in both a pharma and a practice journey: settle before the first pharma contract.
- **Where the doctor sits:** per-script approval for the first 90 days of a new doctor twin, then standing approval with spot audits (this is review mode in Prompt 8).
- **Render on demand vs pre-render:** cache common moments, render individual moments live; text and voice first, video where the moment earns it.
