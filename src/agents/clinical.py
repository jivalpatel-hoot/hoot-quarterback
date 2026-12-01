"""Clinical: what this patient needs to understand next."""

from __future__ import annotations

import re

from agents.base import LLMAgent, Recommendation, Urgency
from hooks.hard_stop import keyword_categories
from quarterback.signals import Signal
from quarterback.twin import PatientTwin, Stage

# The next understanding gap per stage, and words that find the supporting claims in any
# account's library.
STAGE_GAPS: dict[Stage, tuple[str, str]] = {
    Stage.enrolled: ("what the treatment is for and why starting matters", r"slow|used to|earlier"),
    Stage.educated: ("how the treatment fits into daily life", r"once|daily|bedtime|nightly"),
    Stage.deciding: ("what to expect in the first weeks", r"side effect|follow-up|visit"),
    Stage.started: ("how to use the treatment correctly", r"once|daily|bedtime|dose|drop"),
    Stage.onboarding: ("which early side effects are normal", r"side effect"),
    Stage.maintaining: ("why follow-up visits matter", r"follow-up|visit"),
}


class ClinicalAgent(LLMAgent):
    name = "clinical"
    dimension = "clinical_understanding"

    def baseline(self, twin: PatientTwin, question: str, signal: Signal | None) -> Recommendation:
        gap, pattern = STAGE_GAPS.get(twin.stage, STAGE_GAPS[Stage.enrolled])
        library = self.deps.content.claims(twin.account_id)
        claims = [
            c
            for c in library.claims
            if c.allowed_in("education") and re.search(pattern, c.text, re.IGNORECASE)
        ]
        brief = " ".join(c.text for c in claims[:2]) or None
        flags: list[str] = []
        inbound = twin.unanswered_inbound()
        address = f"Explain {gap}."
        urgency = Urgency.low
        if inbound and inbound.text:
            address = f"Answer the patient's question directly, then {gap}."
            urgency = Urgency.medium
            if "clinical_question" in keyword_categories(inbound.text):
                flags.append("needs_clinician")
                urgency = Urgency.high
        return Recommendation(
            agent=self.name,
            address=address,
            clinical_brief=brief,
            urgency=urgency,
            flags=flags,
            claim_context="education",
            confidence=0.5,
        )

    def extra_context(self, twin: PatientTwin, signal: Signal | None) -> str:
        library = self.deps.content.claims(twin.account_id)
        return f"APPROVED CLAIM LIBRARY\n{library.as_prompt_block()}"

    def guard(self, rec: Recommendation, base: Recommendation) -> Recommendation:
        if "needs_clinician" in base.flags and "needs_clinician" not in rec.flags:
            rec.flags = sorted({*rec.flags, "needs_clinician"})
        rec.claim_context = base.claim_context
        return rec
