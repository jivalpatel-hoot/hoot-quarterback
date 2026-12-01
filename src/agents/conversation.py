"""Conversation: answers inbound patient messages in the doctor's voice, within approved bounds.

Triggered by a reply Signal. The orchestrator calls screen() first: if the hard stop fires, the
patient is not answered; escalation takes over and the safe holding message goes out. Otherwise
the orchestrator consults the specialists and hands the Brief here (compose). The answer is one
to three sentences from approved claims, or a plain "outside what I can answer here" with the
human path. If a video would answer better, the Brief is handed to Studio instead. Every
exchange runs a short scoring call that updates the twin. Every answer then passes all hooks.
"""

from __future__ import annotations

import logging
from pathlib import Path

from pydantic import BaseModel, Field

from agents.message_writer import brief_block
from hooks.base import HookContext
from hooks.hard_stop import HardStopFinding, classify_inbound
from quarterback.actions import ProposedAction
from quarterback.brief import Brief
from quarterback.compose import Composer
from quarterback.config import Settings
from quarterback.content import ContentRepo
from quarterback.signals import Signal
from quarterback.twin import SCORE_NAMES, PatientTwin, utcnow
from tools.llm import LLM, LLMError

log = logging.getLogger(__name__)

PROMPT = Path(__file__).with_suffix(".md").read_text()
HUMAN_PATH = "Reply TEAM and someone from our office will reach out."
LOW_LANGUAGE_FIT = 0.4

SCORING_SYSTEM = """You update a patient's engagement scores after one message exchange.
Scores run 0 to 1. Only return a dimension if this exchange gives real evidence about it;
leave the rest null. Dimensions: clinical_understanding, emotional_readiness, behavioral_fit,
financial_confidence, caregiver_alignment, language_fit, adherence_risk. Give one short reason."""


class ConversationReply(BaseModel):
    answer: str
    claim_ids: list[str] = Field(default_factory=list)
    in_library: bool = True
    wants_video: bool = False
    video_reason: str | None = None


class ExchangeScores(BaseModel):
    clinical_understanding: float | None = Field(default=None, ge=0, le=1)
    emotional_readiness: float | None = Field(default=None, ge=0, le=1)
    behavioral_fit: float | None = Field(default=None, ge=0, le=1)
    financial_confidence: float | None = Field(default=None, ge=0, le=1)
    caregiver_alignment: float | None = Field(default=None, ge=0, le=1)
    language_fit: float | None = Field(default=None, ge=0, le=1)
    adherence_risk: float | None = Field(default=None, ge=0, le=1)
    reason: str = ""


class Conversation:
    name = "conversation"

    def __init__(
        self,
        settings: Settings,
        llm: LLM,
        content: ContentRepo,
        studio: Composer | None = None,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.content = content
        self.studio = studio

    async def screen(self, twin: PatientTwin, ctx: HookContext) -> HardStopFinding | None:
        """Hard stop on the latest unanswered message. None if there is nothing to screen."""
        inbound = twin.unanswered_inbound()
        if inbound is None or not inbound.text:
            return None
        return await classify_inbound(inbound.text, ctx)

    async def compose(
        self, brief: Brief, twin: PatientTwin, signal: Signal, feedback: str | None = None
    ) -> ProposedAction:
        inbound = twin.unanswered_inbound()
        question = inbound.text if inbound and inbound.text else ""
        reply = await self._answer(brief, twin, question, feedback)
        await self.score_exchange(twin, question, reply.answer)

        low_language_fit = twin.scores.language_fit.value < LOW_LANGUAGE_FIT
        if (reply.wants_video or low_language_fit) and reply.in_library and self.studio:
            video_brief = brief.model_copy(
                update={
                    "video_needed": True,
                    "patient_specific": True,
                    "what_to_say": f"Answer this question: {question}. {brief.what_to_say}",
                    "provenance": [*brief.provenance, self.name],
                }
            )
            return await self.studio.compose(video_brief, twin, signal, feedback)

        answer = reply.answer.strip()
        if not reply.in_library and HUMAN_PATH not in answer:
            answer = f"{answer} {HUMAN_PATH}"
        return ProposedAction(
            patient_id=twin.patient_id,
            account_id=twin.account_id,
            kind="message",
            purpose="reply",
            channel=brief.channel,
            body=answer,
            claim_context="reply",
            agent_provenance=[*brief.provenance, self.name],
            claims_used=reply.claim_ids,
        )

    async def _answer(
        self, brief: Brief, twin: PatientTwin, question: str, feedback: str | None
    ) -> ConversationReply:
        account = self.content.account(twin.account_id)
        doctor = self.content.doctor(twin.doctor_id)
        library = self.content.claims(twin.account_id)
        recent = [f"{t.direction.value}: {t.text}" for t in twin.last_touches(6) if t.text]
        user = (
            f"DOCTOR\n{doctor.name}, {doctor.specialty}. Style: {'; '.join(doctor.speaking_style)}"
            f"\n\nRECENT MESSAGES\n"
            + ("\n".join(recent) or "none")
            + f"\n\nPATIENT MESSAGE TO ANSWER\n<<<\n{question}\n>>>"
            f"\n\nBRIEF\n{brief_block(brief, twin, account.phi_allowed_in_sms)}"
            f"\nLanguage fit score: {twin.scores.language_fit.value:.2f}"
            f"\n\nAPPROVED CLAIM LIBRARY\n{library.as_prompt_block()}"
        )
        if feedback:
            user += f"\n\nYOUR PREVIOUS ANSWER WAS REJECTED. Fix this:\n{feedback}"
        return await self.llm.structured(
            system=PROMPT,
            user=user,
            output=ConversationReply,
            model=self.settings.model,
            effort="low",
            max_tokens=2000,
        )

    async def score_exchange(self, twin: PatientTwin, question: str, answer: str) -> None:
        current = ", ".join(f"{k}={v:.2f}" for k, v in twin.scores.values().items())
        try:
            scores = await self.llm.structured(
                system=SCORING_SYSTEM,
                user=f"CURRENT SCORES\n{current}\n\nPATIENT\n{question}\n\nREPLY\n{answer}",
                output=ExchangeScores,
                model=self.settings.model,
                effort="low",
                max_tokens=1000,
            )
        except LLMError:
            return
        now = utcnow()
        for name in SCORE_NAMES:
            value = getattr(scores, name)
            if value is not None:
                twin.scores.set(name, value, f"conversation: {scores.reason}"[:200], now)
