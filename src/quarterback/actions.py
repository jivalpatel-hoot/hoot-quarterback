"""Proposed outbound actions: what the quarterback wants to send to a patient."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from quarterback.twin import Channel

ActionPurpose = Literal["journey", "reply", "holding"]


def new_action_id() -> str:
    return f"act_{uuid.uuid4().hex[:16]}"


class ProposedAction(BaseModel):
    action_id: str = Field(default_factory=new_action_id)
    patient_id: str
    account_id: str
    kind: Literal["message", "video"] = "message"
    purpose: ActionPurpose = "journey"
    channel: Channel
    body: str = Field(description="Text Hoot delivers. PHI: never log.")
    script: str | None = Field(default=None, description="Spoken video script. PHI: never log.")
    video_ref: str | None = None
    claim_context: str = Field(
        default="any", description="Context checked against each claim's allowed_contexts"
    )
    send_at: datetime | None = Field(default=None, description="None means as soon as possible")
    agent_provenance: list[str] = Field(default_factory=list)
    claims_used: list[str] = Field(default_factory=list)
    approved_by_hooks: list[str] = Field(default_factory=list)
    hook_notes: list[str] = Field(default_factory=list)

    def patient_text(self) -> str:
        """Every word the patient will read or hear."""
        parts = [self.body]
        if self.script:
            parts.append(self.script)
        return "\n\n".join(p for p in parts if p)
