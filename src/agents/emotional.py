"""Emotional: readiness, fear and trust."""

from __future__ import annotations

from datetime import timedelta

from agents.base import LLMAgent, Move, Recommendation, Urgency
from agents.registry import EMOTION_WORDS
from hooks.hard_stop import keyword_categories
from quarterback.signals import Signal
from quarterback.twin import Direction, PatientTwin, TouchKind

SLOW_REPLY = timedelta(hours=48)


def response_latency(twin: PatientTwin) -> timedelta | None:
    inbound = twin.unanswered_inbound()
    if inbound is None:
        return None
    before = [
        t
        for t in twin.history
        if t.direction == Direction.outbound and t.timestamp < inbound.timestamp
    ]
    return inbound.timestamp - before[-1].timestamp if before else None


class EmotionalAgent(LLMAgent):
    name = "emotional"
    dimension = "emotional_readiness"

    def baseline(self, twin: PatientTwin, question: str, signal: Signal | None) -> Recommendation:
        readiness = twin.scores.emotional_readiness.value
        flags: list[str] = []
        reasons: list[str] = []
        tone = "warm and clear"
        move: Move | None = None
        wait_hours: float | None = None

        inbound = twin.unanswered_inbound()
        if inbound and inbound.text:
            if EMOTION_WORDS.search(inbound.text):
                readiness -= 0.2
                reasons.append("anxious language")
                tone = "gentle and reassuring"
                move, wait_hours = Move.wait, 24
            if "distress" in keyword_categories(inbound.text):
                flags.append("distress")
        latency = response_latency(twin)
        if latency and latency > SLOW_REPLY:
            readiness -= 0.05
            reasons.append("slow to reply")
        watches = [t for t in twin.history if t.kind == TouchKind.watch_event]
        if watches and (watches[-1].watch_pct or 0) < 30:
            readiness -= 0.1
            reasons.append("stopped the last video early")
        readiness = max(0.0, min(1.0, readiness))
        return Recommendation(
            agent=self.name,
            address="Reassure before adding information." if move else "Keep the pace steady.",
            tone=tone,
            suggested_move=move,
            wait_hours=wait_hours,
            urgency=Urgency.medium if move else Urgency.low,
            flags=flags,
            score=readiness,
            score_reason=", ".join(reasons) or "no new emotional signal",
        )

    def guard(self, rec: Recommendation, base: Recommendation) -> Recommendation:
        if "distress" in base.flags:
            rec.flags = sorted({*rec.flags, "distress"})
        if rec.suggested_move not in (None, Move.wait):
            rec.suggested_move = None  # Emotional can pause; it cannot force a send.
        return rec
