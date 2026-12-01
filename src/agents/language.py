"""Language and culture: language, reading level, script constraints."""

from __future__ import annotations

from agents.base import LLMAgent, Recommendation
from agents.registry import SPANISH_HINTS
from quarterback.signals import Signal
from quarterback.twin import PatientTwin

LANGUAGE_NAMES = {"en": "English", "es": "Spanish", "zh": "Chinese", "vi": "Vietnamese"}


class LanguageAgent(LLMAgent):
    name = "language"
    dimension = "language_fit"

    def baseline(self, twin: PatientTwin, question: str, signal: Signal | None) -> Recommendation:
        language = LANGUAGE_NAMES.get(twin.language, twin.language)
        flags: list[str] = []
        fit = twin.scores.language_fit.value
        inbound = twin.unanswered_inbound()
        if inbound and inbound.text and twin.language == "en":
            if SPANISH_HINTS.search(inbound.text.lower()):
                flags.append("language_mismatch")
                language = "Spanish"
                fit = min(fit, 0.3)
        return Recommendation(
            agent=self.name,
            address=f"Speak in {language} at a grade {twin.reading_level} reading level.",
            script_constraints=[
                f"Write in {language}",
                f"Reading level: grade {twin.reading_level}",
                "Use short sentences",
            ],
            video_suggested=True if fit < 0.4 else None,
            flags=flags,
            score=fit,
            score_reason="patient wrote in another language" if flags else "no change",
        )

    def guard(self, rec: Recommendation, base: Recommendation) -> Recommendation:
        if "language_mismatch" in base.flags:
            rec.flags = sorted({*rec.flags, "language_mismatch"})
            rec.script_constraints = list(
                dict.fromkeys([*base.script_constraints, *rec.script_constraints])
            )
        return rec
