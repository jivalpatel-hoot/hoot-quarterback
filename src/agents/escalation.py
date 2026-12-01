"""Escalation (always on): whether a human is needed, which one, and the handoff note."""

from __future__ import annotations

import re

from pydantic import BaseModel

from agents.base import Agent, Move, Recommendation, Urgency
from agents.context import twin_context
from quarterback.signals import Signal
from quarterback.twin import Escalation, PatientTwin
from tools.llm import LLMError

HUMAN_FLAGS = {"needs_clinician", "needs_human", "adverse_event", "distress", "complaint"}
FLAG_ROLE = {
    "needs_clinician": "clinical_question",
    "adverse_event": "adverse_event",
    "distress": "distress",
    "complaint": "complaint",
    "needs_human": "human_request",
}


class HandoffNote(BaseModel):
    note: str


def flags_in_question(question: str) -> set[str]:
    match = re.search(r"Flags from other agents: (.*)\.$", question)
    if not match or match.group(1) == "none":
        return set()
    return {f.strip() for f in match.group(1).split(",")}


class EscalationAgent(Agent):
    name = "escalation"

    async def advise(
        self, twin: PatientTwin, question: str, signal: Signal | None = None
    ) -> Recommendation:
        flags = flags_in_question(question) & HUMAN_FLAGS
        if not flags:
            return Recommendation(agent=self.name, address="No human needed.", confidence=0.8)
        account = self.deps.content.account(twin.account_id)
        primary = next(f for f in FLAG_ROLE if f in flags)
        role = account.escalation_roles.get(FLAG_ROLE[primary], "practice_staff")
        esc = Escalation(
            escalation_id="pending",
            patient_id=twin.patient_id,
            account_id=twin.account_id,
            reason=", ".join(sorted(flags)),
            categories=sorted(flags),
            assignee_role=role,
        )
        return Recommendation(
            agent=self.name,
            address=f"Human needed: {', '.join(sorted(flags))}.",
            suggested_move=Move.escalate,
            urgency=Urgency.high,
            flags=sorted(flags),
            assignee_role=role,
            handoff_note=await self.handoff(twin, esc),
            confidence=0.9,
        )

    async def handoff(self, twin: PatientTwin, esc: Escalation) -> str:
        user = (
            f"ESCALATION\nreason: {esc.reason}\ncategories: {', '.join(esc.categories)}\n"
            f"assignee role: {esc.assignee_role}\n\n{twin_context(twin, None, touches=10)}"
        )
        try:
            result = await self.deps.llm.structured(
                system=self.prompt(),
                user=user,
                output=HandoffNote,
                model=self.deps.settings.model,
                effort="low",
                max_tokens=2000,
            )
            return result.note
        except LLMError:
            return template_note(twin, esc)


def template_note(twin: PatientTwin, esc: Escalation) -> str:
    inbound = twin.last_inbound()
    lines = [
        f"Escalated for: {esc.reason}. Route to: {esc.assignee_role}.",
        f"Stage: {twin.stage.value}. Decision maker: {twin.decision_maker.value}. "
        f"Language: {twin.language}.",
    ]
    if inbound and inbound.text:
        lines.append(f'Latest message ({inbound.timestamp:%Y-%m-%d %H:%M} UTC): "{inbound.text}"')
    lines.append("First step: call the patient back and confirm what they need.")
    return "\n".join(lines)
