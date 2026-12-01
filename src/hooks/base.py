"""Hook framework.

Every hook takes (twin, proposed_action, ctx) and returns Allow, Block(reason) or
Modify(new_action). Hooks run in a fixed order; the first Block stops everything.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from quarterback.actions import ProposedAction
from quarterback.config import Settings
from quarterback.content import AccountConfig, ClaimLibrary
from quarterback.twin import Escalation, PatientTwin
from tools.llm import LLM


@dataclass(frozen=True)
class Allow:
    hook: str
    decision: Literal["allow"] = "allow"


@dataclass(frozen=True)
class Block:
    hook: str
    reason: str
    escalation: Escalation | None = None
    decision: Literal["block"] = "block"


@dataclass(frozen=True)
class Modify:
    hook: str
    action: ProposedAction
    note: str = ""
    decision: Literal["modify"] = "modify"


HookResult = Allow | Block | Modify


@dataclass
class HookContext:
    settings: Settings
    llm: LLM
    now: datetime
    account: AccountConfig
    claims: ClaimLibrary
    record: bool = True
    """When False (review-mode preview), provenance does not append a touch to the twin."""
    extra: dict[str, object] = field(default_factory=dict)


Hook = Callable[[PatientTwin, ProposedAction, HookContext], Awaitable[HookResult]]


class HookOutcome(BaseModel):
    hook: str
    decision: Literal["allow", "block", "modify"]
    reason: str = ""


class PipelineResult(BaseModel):
    allowed: bool
    action: ProposedAction
    blocked_by: str | None = None
    reason: str | None = None
    escalation: Escalation | None = None
    outcomes: list[HookOutcome]
