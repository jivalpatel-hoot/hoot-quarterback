"""The specialist agent interface.

Specialists advise the quarterback; they never contact the patient. Each one answers a specific
question about one patient with a short structured Recommendation.
"""

from __future__ import annotations

import inspect
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from quarterback.config import Settings
from quarterback.content import ContentRepo
from quarterback.signals import Signal
from quarterback.twin import Channel, DecisionMaker, PatientTwin, ScoreName, utcnow
from tools.llm import LLM, Effort, LLMError


class Move(StrEnum):
    send = "send"
    wait = "wait"
    act = "act"
    escalate = "escalate"


class Urgency(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"


URGENCY_RANK = {Urgency.low: 0, Urgency.medium: 1, Urgency.high: 2}


class Recommendation(BaseModel):
    agent: str
    address: str = Field(default="", description="The gap or topic to address next")
    tone: str = ""
    framing: str = ""
    urgency: Urgency = Urgency.low
    flags: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0, le=1)
    suggested_move: Move | None = None
    wait_hours: float | None = None
    veto: bool = False
    veto_reason: str | None = None
    channel: Channel | None = None
    audience: DecisionMaker | None = None
    video_suggested: bool | None = None
    clinical_brief: str | None = None
    script_constraints: list[str] = Field(default_factory=list)
    claim_context: str | None = None
    handoff_note: str | None = None
    assignee_role: str | None = None
    score: float | None = Field(default=None, ge=0, le=1, description="Agent's own dimension")
    score_reason: str | None = None


@dataclass
class AgentDeps:
    settings: Settings
    llm: LLM
    content: ContentRepo

    def now(self) -> datetime:
        return utcnow()


class Agent(ABC):
    name: str
    dimension: ScoreName | None = None

    def __init__(self, deps: AgentDeps) -> None:
        self.deps = deps

    @abstractmethod
    async def advise(
        self, twin: PatientTwin, question: str, signal: Signal | None = None
    ) -> Recommendation: ...

    def prompt(self) -> str:
        """The agent's system prompt, kept in a .md file beside its module."""
        path = Path(inspect.getfile(type(self))).with_suffix(".md")
        return path.read_text() if path.exists() else ""


class AgentAdvice(BaseModel):
    """What the model returns. Merged with the agent's deterministic baseline."""

    address: str = Field(description="The gap or topic to address next, one sentence")
    tone: str = ""
    framing: str = ""
    urgency: Urgency = Urgency.low
    flags: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0, le=1)
    suggested_move: Literal["send", "wait"] | None = None
    wait_hours: float | None = None
    video_suggested: bool | None = None
    clinical_brief: str | None = None
    script_constraints: list[str] = Field(default_factory=list)
    score: float | None = Field(default=None, ge=0, le=1)
    score_reason: str | None = None


class LLMAgent(Agent):
    """Deterministic baseline, refined by Claude, then guarded.

    The baseline encodes rules that must hold regardless of the model (for example, a price
    question is always high urgency for financial). If the model call fails the baseline is
    returned. guard() re-applies the baseline's floors after merging.
    """

    effort: Effort = "low"

    @abstractmethod
    def baseline(
        self, twin: PatientTwin, question: str, signal: Signal | None
    ) -> Recommendation: ...

    def extra_context(self, twin: PatientTwin, signal: Signal | None) -> str:
        return ""

    def merge(self, base: Recommendation, advice: AgentAdvice) -> Recommendation:
        rec = base.model_copy(deep=True)
        rec.address = advice.address or base.address
        rec.tone = advice.tone or base.tone
        rec.framing = advice.framing or base.framing
        rec.urgency = max(base.urgency, advice.urgency, key=URGENCY_RANK.__getitem__)
        rec.flags = sorted(set(base.flags) | set(advice.flags))
        rec.confidence = advice.confidence
        if advice.suggested_move:
            rec.suggested_move = Move(advice.suggested_move)
            rec.wait_hours = advice.wait_hours or base.wait_hours
        if advice.video_suggested is not None:
            rec.video_suggested = advice.video_suggested
        rec.clinical_brief = advice.clinical_brief or base.clinical_brief
        rec.script_constraints = list(
            dict.fromkeys([*base.script_constraints, *advice.script_constraints])
        )
        if advice.score is not None:
            rec.score = advice.score
            rec.score_reason = advice.score_reason or base.score_reason
        return rec

    def guard(self, rec: Recommendation, base: Recommendation) -> Recommendation:
        return rec

    async def advise(
        self, twin: PatientTwin, question: str, signal: Signal | None = None
    ) -> Recommendation:
        from agents.context import twin_context

        base = self.baseline(twin, question, signal)
        user = f"QUESTION\n{question}\n\n{twin_context(twin, signal)}"
        extra = self.extra_context(twin, signal)
        if extra:
            user += f"\n\n{extra}"
        baseline_json = base.model_dump_json(exclude_none=True)
        user += f"\n\nBASELINE FROM RULES (refine, do not contradict hard facts)\n{baseline_json}"
        try:
            advice = await self.deps.llm.structured(
                system=self.prompt(),
                user=user,
                output=AgentAdvice,
                model=self.deps.settings.model,
                effort=self.effort,
                max_tokens=4000,
            )
        except LLMError:
            base.confidence = min(base.confidence, 0.4)
            return base
        return self.guard(self.merge(base, advice), base)
