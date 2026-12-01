"""The Brief: the single resolved instruction the quarterback hands to production."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from agents.base import Move
from quarterback.twin import Channel, DecisionMaker


class Brief(BaseModel):
    move: Move
    what_to_say: str = ""
    tone: str = "warm and clear"
    framing: str = ""
    channel: Channel = Channel.sms
    send_at: datetime | None = None
    video_needed: bool = False
    patient_specific: bool = True
    moment: str | None = Field(
        default=None, description="Common moment (welcome, cost, first_dose_reminder) if any"
    )
    escalate: bool = False
    escalate_reason: str | None = None
    wait_hours: float | None = None
    wait_reason: str | None = None
    audience: DecisionMaker = DecisionMaker.self_
    language: str = "en"
    reading_level: int = 6
    script_constraints: list[str] = Field(default_factory=list)
    clinical_brief: str | None = None
    claim_context: str = "education"
    flags: list[str] = Field(default_factory=list)
    provenance: list[str] = Field(default_factory=list)
    vetoed_by: list[str] = Field(default_factory=list)
