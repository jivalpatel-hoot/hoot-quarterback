"""The patient twin: the single record describing one enrolled patient.

Read and written on every wake. Contains PHI: never log a twin or any of its text fields.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(UTC)


class Stage(StrEnum):
    enrolled = "enrolled"
    educated = "educated"
    deciding = "deciding"
    started = "started"
    onboarding = "onboarding"
    maintaining = "maintaining"
    completed = "completed"
    paused = "paused"
    escalated = "escalated"


class Channel(StrEnum):
    sms = "sms"
    rcs = "rcs"
    email = "email"


class DecisionMaker(StrEnum):
    self_ = "self"
    parent = "parent"
    caregiver = "caregiver"
    spouse = "spouse"


class Direction(StrEnum):
    inbound = "inbound"
    outbound = "outbound"


class TouchKind(StrEnum):
    video = "video"
    text = "text"
    question = "question"
    reply = "reply"
    watch_event = "watch_event"
    system_event = "system_event"


class Consent(BaseModel):
    sms_opted_in: bool = False
    rcs_opted_in: bool = False
    email_opted_in: bool = False
    voice_opted_in: bool = False
    quiet_hours_start: int = Field(default=21, ge=0, le=23, description="Local hour, 24h clock")
    quiet_hours_end: int = Field(default=8, ge=0, le=23, description="Local hour, 24h clock")
    timezone: str = "America/New_York"
    opted_out_at: datetime | None = None
    consent_source: str = "hoot_enrollment"

    def channel_opted_in(self, channel: Channel) -> bool:
        return {
            Channel.sms: self.sms_opted_in,
            Channel.rcs: self.rcs_opted_in,
            Channel.email: self.email_opted_in,
        }[channel]


class Score(BaseModel):
    value: float = Field(default=0.5, ge=0.0, le=1.0)
    last_updated: datetime = Field(default_factory=utcnow)
    reason: str = "initial default"


ScoreName = Literal[
    "clinical_understanding",
    "emotional_readiness",
    "behavioral_fit",
    "financial_confidence",
    "caregiver_alignment",
    "language_fit",
    "adherence_risk",
]
SCORE_NAMES: tuple[ScoreName, ...] = (
    "clinical_understanding",
    "emotional_readiness",
    "behavioral_fit",
    "financial_confidence",
    "caregiver_alignment",
    "language_fit",
    "adherence_risk",
)


class Scores(BaseModel):
    clinical_understanding: Score = Field(default_factory=Score)
    emotional_readiness: Score = Field(default_factory=Score)
    behavioral_fit: Score = Field(default_factory=Score)
    financial_confidence: Score = Field(default_factory=Score)
    caregiver_alignment: Score = Field(default_factory=Score)
    language_fit: Score = Field(default_factory=Score)
    adherence_risk: Score = Field(default=Score(value=0.0))

    def get(self, name: ScoreName) -> Score:
        return getattr(self, name)

    def set(self, name: ScoreName, value: float, reason: str, at: datetime | None = None) -> None:
        clamped = min(1.0, max(0.0, value))
        setattr(self, name, Score(value=clamped, reason=reason, last_updated=at or utcnow()))

    def values(self) -> dict[str, float]:
        return {n: self.get(n).value for n in SCORE_NAMES}


class TouchRecord(BaseModel):
    timestamp: datetime = Field(default_factory=utcnow)
    direction: Direction
    channel: Channel | None = None
    kind: TouchKind
    content_ref: str | None = None
    text: str | None = Field(default=None, description="Message body. PHI: never log.")
    watch_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    agent_provenance: list[str] = Field(default_factory=list)
    claims_used: list[str] = Field(default_factory=list)
    approved_by_hooks: list[str] = Field(default_factory=list)


class Escalation(BaseModel):
    escalation_id: str
    patient_id: str
    account_id: str
    reason: str
    categories: list[str] = Field(default_factory=list)
    assignee_role: str = "practice_staff"
    handoff_note: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    resolved_at: datetime | None = None
    resolution_note: str | None = None
    resume_stage: Stage | None = None


class PatientTwin(BaseModel):
    patient_id: str
    account_id: str
    journey_id: str
    first_name: str | None = Field(default=None, description="PHI: never log.")
    stage: Stage = Stage.enrolled
    language: str = "en"
    reading_level: int = Field(default=6, description="Target US grade level for patient text")
    channel_preference: Channel = Channel.sms
    decision_maker: DecisionMaker = DecisionMaker.self_
    consent: Consent = Field(default_factory=Consent)
    scores: Scores = Field(default_factory=Scores)
    scores_at_last_wake: dict[str, float] = Field(default_factory=dict)
    history: list[TouchRecord] = Field(default_factory=list)
    predicted_dropoff: dict[str, float] = Field(default_factory=dict)
    open_escalation: Escalation | None = None
    last_escalation_resolved_at: datetime | None = None
    doctor_id: str
    approved_content_set_id: str
    timer_at: datetime | None = None
    timer_reason: str | None = None
    agent_session_id: str | None = None
    pending_action: dict[str, Any] | None = Field(
        default=None, description="An approved send deferred to a later time (quiet hours)"
    )
    recent_signal_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    def last_touches(self, n: int = 5) -> list[TouchRecord]:
        return self.history[-n:]

    def last_inbound(self) -> TouchRecord | None:
        for touch in reversed(self.history):
            if touch.direction == Direction.inbound and touch.text:
                return touch
        return None

    def last_outbound(self) -> TouchRecord | None:
        for touch in reversed(self.history):
            if touch.direction == Direction.outbound:
                return touch
        return None

    def unanswered_inbound(self) -> TouchRecord | None:
        """Latest inbound text not yet followed by an outbound touch or a resolved escalation."""
        inbound = self.last_inbound()
        if inbound is None:
            return None
        outbound = self.last_outbound()
        if outbound and outbound.timestamp >= inbound.timestamp:
            return None
        resolved = self.last_escalation_resolved_at
        if resolved and resolved >= inbound.timestamp:
            return None
        return inbound

    def score_deltas(self) -> dict[str, float]:
        current = self.scores.values()
        return {k: current[k] - self.scores_at_last_wake.get(k, current[k]) for k in current}
