"""Writes short text messages in the doctor's voice from a Brief."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from quarterback.actions import ProposedAction
from quarterback.brief import Brief
from quarterback.config import Settings
from quarterback.content import ContentRepo
from quarterback.signals import Signal
from quarterback.twin import PatientTwin
from tools.llm import LLM

PROMPT = (Path(__file__).parent / "prompts" / "message_writer.md").read_text()


class WrittenMessage(BaseModel):
    body: str
    claim_ids: list[str] = Field(default_factory=list)


def brief_block(brief: Brief, twin: PatientTwin, phi_allowed: bool) -> str:
    lines = [
        f"Patient first name: {twin.first_name or 'not given'}",
        f"Audience: {brief.audience.value}",
        f"Channel: {brief.channel.value}",
        f"PHI allowed in text: {'yes' if phi_allowed or brief.channel.value == 'email' else 'no'}",
        f"Language: {brief.language}; reading level: grade {brief.reading_level}",
        f"What to say: {brief.what_to_say or 'a short, warm check-in with one next step'}",
        f"Tone: {brief.tone}",
        f"Framing: {brief.framing or 'plain'}",
        f"Claim context: {brief.claim_context}",
    ]
    if brief.clinical_brief:
        lines.append(f"Clinical brief: {brief.clinical_brief}")
    if brief.script_constraints:
        lines.append("Constraints: " + "; ".join(brief.script_constraints))
    return "\n".join(lines)


class MessageWriter:
    name = "message_writer"

    def __init__(self, settings: Settings, llm: LLM, content: ContentRepo) -> None:
        self.settings = settings
        self.llm = llm
        self.content = content

    async def compose(
        self,
        brief: Brief,
        twin: PatientTwin,
        signal: Signal,
        feedback: str | None = None,
    ) -> ProposedAction:
        account = self.content.account(twin.account_id)
        library = self.content.claims(twin.account_id)
        doctor = self.content.doctor(twin.doctor_id)
        user = (
            f"DOCTOR\n{doctor.name}, {doctor.specialty}. Style: {'; '.join(doctor.speaking_style)}"
            f"\n\nBRIEF\n{brief_block(brief, twin, account.phi_allowed_in_sms)}"
            f"\n\nAPPROVED CLAIM LIBRARY\n{library.as_prompt_block()}"
        )
        if feedback:
            user += f"\n\nYOUR PREVIOUS DRAFT WAS REJECTED. Fix this and try again:\n{feedback}"
        written = await self.llm.structured(
            system=PROMPT, user=user, output=WrittenMessage, model=self.settings.model, effort="low"
        )
        return ProposedAction(
            patient_id=twin.patient_id,
            account_id=twin.account_id,
            kind="message",
            purpose="reply" if signal.kind.value == "reply" else "journey",
            channel=brief.channel,
            body=written.body,
            claim_context=brief.claim_context,
            agent_provenance=[*brief.provenance, self.name],
            claims_used=written.claim_ids,
        )
