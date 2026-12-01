"""Caregiver and family: who really decides."""

from __future__ import annotations

from agents.base import LLMAgent, Recommendation
from agents.registry import CAREGIVER_WORDS
from quarterback.signals import Signal
from quarterback.twin import DecisionMaker, PatientTwin


class CaregiverAgent(LLMAgent):
    name = "caregiver"
    dimension = "caregiver_alignment"

    def baseline(self, twin: PatientTwin, question: str, signal: Signal | None) -> Recommendation:
        inbound = twin.unanswered_inbound()
        other_decider = bool(inbound and inbound.text and CAREGIVER_WORDS.search(inbound.text))
        audience = twin.decision_maker
        who = {
            DecisionMaker.parent: "the parent, as a partner in the child's care",
            DecisionMaker.caregiver: "the caregiver, with the patient's goals in mind",
            DecisionMaker.spouse: "the couple together",
            DecisionMaker.self_: "the patient directly",
        }[audience]
        flags = ["second_thread_needed"] if other_decider else []
        alignment = twin.scores.caregiver_alignment.value - (0.15 if other_decider else 0)
        return Recommendation(
            agent=self.name,
            address=f"Speak to {who}."
            + (
                " Offer a short summary they can share with the other decision maker."
                if other_decider
                else ""
            ),
            audience=audience,
            flags=flags,
            score=max(0.0, alignment),
            score_reason="another person is part of the decision" if other_decider else "no change",
        )

    def guard(self, rec: Recommendation, base: Recommendation) -> Recommendation:
        rec.audience = base.audience
        return rec
