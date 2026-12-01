"""Writes a 30 to 60 second script in the doctor's voice from a Brief."""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, Field

from quarterback.brief import Brief
from quarterback.config import Settings
from quarterback.content import ClaimLibrary, DoctorProfile
from quarterback.twin import PatientTwin
from tools.llm import LLM

PROMPT = Path(__file__).with_suffix(".md").read_text()
MIN_WORDS, MAX_WORDS = 75, 150
BANNED = re.compile(r"\bhonest(ly)?\b", re.IGNORECASE)
EN_DASH, EM_DASH = chr(0x2013), chr(0x2014)
DASHES = re.compile(rf"\s*[{EN_DASH}{EM_DASH}]\s*")


class ScriptDraft(BaseModel):
    script: str
    claim_ids: list[str] = Field(default_factory=list)


class ScriptRuleError(ValueError):
    pass


def enforce_rules(draft: ScriptDraft, first_name: str | None) -> ScriptDraft:
    """Mechanical rules checked in code. Dashes are fixed; other problems raise."""
    script = DASHES.sub(": ", draft.script).strip()
    problems = []
    if BANNED.search(script):
        problems.append('uses the word "honest"')
    words = len(script.split())
    if not MIN_WORDS <= words <= MAX_WORDS:
        problems.append(f"is {words} words; it must be {MIN_WORDS} to {MAX_WORDS}")
    if first_name:
        first_sentence = re.split(r"(?<=[.!?:])\s", script, maxsplit=1)[0]
        if first_name.lower() not in first_sentence.lower():
            problems.append(f"does not address {first_name} in the first sentence")
    if problems:
        raise ScriptRuleError("; ".join(problems))
    return draft.model_copy(update={"script": script})


class ScriptWriter:
    def __init__(self, settings: Settings, llm: LLM) -> None:
        self.settings = settings
        self.llm = llm

    async def write(
        self,
        brief: Brief,
        twin: PatientTwin,
        doctor: DoctorProfile,
        library: ClaimLibrary,
        feedback: str | None = None,
    ) -> ScriptDraft:
        """Write a script. A non patient-specific brief gets a reusable script with no name."""
        first_name = twin.first_name if brief.patient_specific else None
        user = "\n".join(
            [
                "DOCTOR",
                f"{doctor.name}, {doctor.specialty}"
                + (f", {doctor.practice_name}" if doctor.practice_name else ""),
                "Speaking style: " + "; ".join(doctor.speaking_style),
                "",
                "BRIEF",
                "First name: "
                + (first_name or "none (reusable video: no name, no personal details)"),
                f"Audience: {brief.audience.value}",
                f"Moment: {brief.moment or 'patient specific'}",
                f"What to say: {brief.what_to_say or 'a warm introduction and one next step'}",
                f"Clinical brief: {brief.clinical_brief or 'none'}",
                f"Tone: {brief.tone}; framing: {brief.framing or 'plain'}",
                f"Language: {brief.language}; reading level: grade {brief.reading_level}",
                f"Claim context: {brief.claim_context}",
                "Constraints: " + ("; ".join(brief.script_constraints) or "none"),
                "",
                "APPROVED CLAIM LIBRARY",
                library.as_prompt_block(),
            ]
        )
        if feedback:
            user += f"\n\nYOUR PREVIOUS SCRIPT WAS REJECTED. Fix exactly this:\n{feedback}"
        draft = await self.llm.structured(
            system=PROMPT, user=user, output=ScriptDraft, model=self.settings.model, effort="medium"
        )
        return enforce_rules(draft, first_name)
