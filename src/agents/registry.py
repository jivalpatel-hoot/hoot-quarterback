"""Which specialists to consult on a wake.

Rule: consult the agents whose score moved by more than 0.1 since the last wake, plus any agent
the signal maps to. Consent and escalation are always on. Safety and consent are also enforced
by the hooks regardless of what is consulted here.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from quarterback.signals import Signal, SignalKind
from quarterback.twin import Direction, PatientTwin

if TYPE_CHECKING:
    from agents.base import Agent, AgentDeps

SCORE_DELTA_THRESHOLD = 0.1
SILENCE_THRESHOLD = timedelta(hours=72)

ALWAYS_ON = ["consent", "escalation"]
UNDERSTAND = ["clinical", "emotional", "behavioral", "financial", "caregiver", "language"]

DIMENSION_AGENT = {
    "clinical_understanding": "clinical",
    "emotional_readiness": "emotional",
    "behavioral_fit": "behavioral",
    "financial_confidence": "financial",
    "caregiver_alignment": "caregiver",
    "language_fit": "language",
    "adherence_risk": "behavioral",
}

COST_WORDS = re.compile(
    r"\b(cost|costs|price|pricing|how much|afford|expensive|insurance|copay|co-pay|pay|"
    r"payment|coverage|covered|bill|deductible|cuanto|precio)\b",
    re.IGNORECASE,
)
EMOTION_WORDS = re.compile(
    r"\b(worried|worry|scared|afraid|nervous|anxious|unsure|not sure|overwhelmed|stress|"
    r"hesitant|don'?t know)\b",
    re.IGNORECASE,
)
CAREGIVER_WORDS = re.compile(
    r"\b(my (husband|wife|partner|son|daughter|mom|mother|dad|father|kid|child)|"
    r"his (dad|mom|father|mother)|her (dad|mom|father|mother)|we need to (talk|decide)|"
    r"ask my)\b",
    re.IGNORECASE,
)
NON_ASCII_LETTERS = re.compile(r"[^\x00-\x7f]")
SPANISH_HINTS = re.compile(r"\b(hola|gracias|cuanto|cuesta|por favor|que|es|mi hijo|mi hija)\b")


def silence(twin: PatientTwin, now: datetime) -> timedelta | None:
    """How long since the patient last said or watched anything, if they ever did."""
    last = next((t for t in reversed(twin.history) if t.direction == Direction.inbound), None)
    reference = last.timestamp if last else (twin.history[0].timestamp if twin.history else None)
    return now - reference if reference else None


def agents_for_signal(twin: PatientTwin, signal: Signal, now: datetime) -> set[str]:
    chosen: set[str] = set()
    text = str(signal.payload.get("body") or "")
    if signal.kind == SignalKind.enrollment:
        chosen |= {"clinical", "caregiver", "language", "behavioral"}
    elif signal.kind == SignalKind.reply:
        chosen.add("clinical")
        if COST_WORDS.search(text):
            chosen.add("financial")
        if EMOTION_WORDS.search(text):
            chosen.add("emotional")
        if CAREGIVER_WORDS.search(text):
            chosen.add("caregiver")
        if NON_ASCII_LETTERS.search(text) or SPANISH_HINTS.search(text.lower()):
            chosen.add("language")
    elif signal.kind == SignalKind.watch_event:
        pct = float(signal.payload.get("watch_pct") or 0)
        chosen |= {"emotional", "behavioral"} if pct < 50 else {"clinical"}
    elif signal.kind == SignalKind.timer:
        gap = silence(twin, now)
        if gap is not None and gap >= SILENCE_THRESHOLD:
            chosen |= {"emotional", "behavioral"}
        else:
            chosen.add("behavioral")
    return chosen


def agents_for_score_deltas(twin: PatientTwin) -> set[str]:
    return {
        DIMENSION_AGENT[name]
        for name, delta in twin.score_deltas().items()
        if abs(delta) > SCORE_DELTA_THRESHOLD
    }


def select_agents(twin: PatientTwin, signal: Signal, now: datetime) -> list[str]:
    """Agents to consult, in a stable order: understand-the-patient first, always-on last."""
    if signal.kind in (SignalKind.opt_out, SignalKind.delivery_status, SignalKind.system):
        chosen: set[str] = set()
    else:
        chosen = agents_for_signal(twin, signal, now) | agents_for_score_deltas(twin)
    return [a for a in UNDERSTAND if a in chosen] + ALWAYS_ON


def build_default_agents(deps: AgentDeps) -> dict[str, Agent]:
    """All advisory agents by name. Learning is an observer, not an adviser."""
    from agents.behavioral import BehavioralAgent
    from agents.caregiver import CaregiverAgent
    from agents.clinical import ClinicalAgent
    from agents.consent import ConsentAgent
    from agents.emotional import EmotionalAgent
    from agents.escalation import EscalationAgent
    from agents.financial import FinancialAgent
    from agents.language import LanguageAgent

    agents: list[Agent] = [
        ClinicalAgent(deps),
        EmotionalAgent(deps),
        BehavioralAgent(deps),
        FinancialAgent(deps),
        CaregiverAgent(deps),
        LanguageAgent(deps),
        ConsentAgent(deps),
        EscalationAgent(deps),
    ]
    return {a.name: a for a in agents}
