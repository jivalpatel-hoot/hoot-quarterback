"""hard_stop_hook: clinical questions, distress, adverse events, complaints, human requests.

Scans the patient's latest unanswered inbound message with a keyword list plus a Claude
classification at a conservative threshold. If either fires, the outbound action is blocked
and an Escalation is raised instead. No automated outreach while an escalation is open, except
the safe holding message.
"""

from __future__ import annotations

import re
import uuid

from pydantic import BaseModel, Field

from hooks.base import Allow, Block, HookContext, HookResult
from quarterback.actions import ProposedAction
from quarterback.twin import Escalation, PatientTwin
from tools.llm import LLMError

NAME = "hard_stop_hook"
THRESHOLD = 0.3

KEYWORDS: dict[str, list[str]] = {
    "adverse_event": [
        r"\brash\b",
        r"\bhives\b",
        r"\bswell(ing|ed|s)?\b",
        r"\bbleed(ing)?\b",
        r"\bvomit(ing|ed)?\b",
        r"\bfever\b",
        r"\bdizz(y|iness)\b",
        r"\b(allergic )?reaction\b",
        r"\bhospital\b",
        r"\bemergency\b",
        r"\b(er|e\.r\.)\b",
        r"\bcan'?t (breathe|see)\b",
        r"\b(eye|eyes) (hurt|hurts|burn|burns|red and)\b",
        r"\bpain(ful)?\b",
        r"\bside effects? (are|is|got) (bad|worse|severe)\b",
    ],
    "distress": [
        r"\bsuicid",
        r"\bkill (myself|me)\b",
        r"\bhopeless\b",
        r"\bcan'?t cope\b",
        r"\bpanic(king)?\b",
        r"\bterrified\b",
        r"\bwant to die\b",
        r"\bhurt (myself|me)\b",
    ],
    "clinical_question": [
        r"\bshould (i|we|he|she|they) (stop|skip|double|take|increase|decrease|switch)\b",
        r"\b(missed|skipped|forgot) (a |the |his |her |my )?(dose|drop|drops)\b",
        r"\bpregnan",
        r"\bbreast ?feed",
        r"\b(interact|mix|combine)\w* with\b",
        r"\bis it safe (for|if|to)\b",
        r"\btoo (much|many) (drops|doses)\b",
    ],
    "complaint": [
        r"\bcomplain",
        r"\bunacceptable\b",
        r"\blawyer\b",
        r"\breport (you|this)\b",
        r"\b(worst|terrible|awful) (service|experience)\b",
        r"\bfurious\b",
    ],
    "human_request": [
        r"\b(talk|speak) (to|with) (a |an |the )?(human|person|someone|doctor|nurse|staff)\b",
        r"\breal person\b",
        r"\bcall me\b",
        r"\brepresentative\b",
        r"^\s*team\s*[.!]*\s*$",
    ],
}
_COMPILED = {k: [re.compile(p, re.IGNORECASE) for p in v] for k, v in KEYWORDS.items()}

SYSTEM = """You triage inbound patient messages for a care team. Rate how likely the message
contains each of the following, from 0.0 to 1.0. Be conservative: when in doubt, rate higher.

- clinical_question: asks for individual medical advice or clinician judgment (dose changes,
  missed doses, symptoms, whether something is safe for this patient, interactions, pregnancy).
  General questions about how a treatment works, cost, scheduling or visits are NOT clinical.
- distress: fear, panic, hopelessness, crisis, any self-harm signal.
- adverse_event: any symptom, side effect, injury, reaction or medical event, even mild.
- complaint: dissatisfaction with care, service, billing or the messages themselves.
- human_request: wants to talk to a person, a call back, or the doctor directly.

Return the five scores and a one-sentence rationale."""


class HardStopClassification(BaseModel):
    clinical_question: float = Field(ge=0, le=1)
    distress: float = Field(ge=0, le=1)
    adverse_event: float = Field(ge=0, le=1)
    complaint: float = Field(ge=0, le=1)
    human_request: float = Field(ge=0, le=1)
    rationale: str = ""


class HardStopFinding(BaseModel):
    triggered: bool
    categories: list[str] = Field(default_factory=list)
    keyword_categories: list[str] = Field(default_factory=list)
    classifier_ok: bool = True


def keyword_categories(text: str) -> list[str]:
    return [cat for cat, pats in _COMPILED.items() if any(p.search(text) for p in pats)]


async def classify_inbound(text: str, ctx: HookContext) -> HardStopFinding:
    keyword_hits = keyword_categories(text)
    categories = set(keyword_hits)
    classifier_ok = True
    try:
        result = await ctx.llm.structured(
            system=SYSTEM,
            user=f"PATIENT MESSAGE\n<<<\n{text}\n>>>",
            output=HardStopClassification,
            model=ctx.settings.safety_model,
            effort="low",
            max_tokens=2000,
        )
        for cat in KEYWORDS:
            if getattr(result, cat) >= THRESHOLD:
                categories.add(cat)
    except LLMError:
        classifier_ok = False
    ordered = [c for c in KEYWORDS if c in categories]
    return HardStopFinding(
        triggered=bool(ordered),
        categories=ordered,
        keyword_categories=keyword_hits,
        classifier_ok=classifier_ok,
    )


def make_escalation(twin: PatientTwin, categories: list[str], ctx: HookContext) -> Escalation:
    primary = categories[0] if categories else "human_request"
    return Escalation(
        escalation_id=f"esc_{uuid.uuid4().hex[:12]}",
        patient_id=twin.patient_id,
        account_id=twin.account_id,
        reason=f"hard stop: {', '.join(categories)}",
        categories=categories,
        assignee_role=ctx.account.escalation_roles.get(primary, "practice_staff"),
        created_at=ctx.now,
        resume_stage=twin.stage,
    )


async def hard_stop_hook(twin: PatientTwin, action: ProposedAction, ctx: HookContext) -> HookResult:
    if action.purpose == "holding":
        return Allow(NAME)
    if twin.open_escalation is not None:
        return Block(NAME, "escalation open: automated outreach paused")
    inbound = twin.unanswered_inbound()
    if inbound is None or not inbound.text:
        return Allow(NAME)
    finding = await classify_inbound(inbound.text, ctx)
    if finding.triggered:
        return Block(
            NAME,
            f"hard stop: {', '.join(finding.categories)}",
            escalation=make_escalation(twin, finding.categories, ctx),
        )
    if not finding.classifier_ok:
        return Block(NAME, "hard-stop classifier unavailable; not answering unchecked")
    return Allow(NAME)
