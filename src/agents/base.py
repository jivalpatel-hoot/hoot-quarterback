"""The specialist agent interface.

Specialists advise the quarterback; they never contact the patient. Each one answers a specific
question about one patient with a short structured Recommendation.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from quarterback.config import Settings
from quarterback.content import ContentRepo
from quarterback.signals import Signal
from quarterback.twin import Channel, DecisionMaker, PatientTwin, ScoreName, utcnow
from tools.llm import LLM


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
        path = Path(__file__).parent / "prompts" / f"{self.name}.md"
        return path.read_text() if path.exists() else ""
