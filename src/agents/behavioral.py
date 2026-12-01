"""Behavioral: hook, framing, story vs data, size of the ask."""

from __future__ import annotations

from agents.base import LLMAgent, Recommendation
from quarterback.signals import Signal
from quarterback.twin import DecisionMaker, Direction, PatientTwin, TouchKind


def ask_size(readiness: float) -> str:
    if readiness < 0.4:
        return "ask: just watch this"
    if readiness < 0.7:
        return "ask: pick a week"
    return "ask: book now"


class BehavioralAgent(LLMAgent):
    name = "behavioral"
    dimension = "behavioral_fit"

    def baseline(self, twin: PatientTwin, question: str, signal: Signal | None) -> Recommendation:
        watches = [t.watch_pct or 0 for t in twin.history if t.kind == TouchKind.watch_event]
        texts_sent = sum(
            1
            for t in twin.history
            if t.direction == Direction.outbound and t.kind == TouchKind.text
        )
        replies = sum(1 for t in twin.history if t.kind in (TouchKind.reply, TouchKind.question))
        avg_watch = sum(watches) / len(watches) if watches else None
        reply_rate = replies / texts_sent if texts_sent else None
        video = avg_watch is not None and avg_watch >= 50 and (reply_rate or 0) < 0.5
        story = twin.decision_maker in (DecisionMaker.parent, DecisionMaker.caregiver)
        readiness = (
            twin.scores.emotional_readiness.value + twin.scores.clinical_understanding.value
        ) / 2
        return Recommendation(
            agent=self.name,
            address="Lead with what other families noticed."
            if story
            else "Lead with one clear benefit.",
            framing=f"gain, {'story' if story else 'data'}",
            video_suggested=video if watches else None,
            script_constraints=[ask_size(readiness)],
            score=twin.scores.behavioral_fit.value,
            score_reason="baseline from watch and reply history",
        )

    def guard(self, rec: Recommendation, base: Recommendation) -> Recommendation:
        if not any(c.startswith("ask:") for c in rec.script_constraints):
            rec.script_constraints = [*rec.script_constraints, *base.script_constraints]
        return rec
