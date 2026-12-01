"""Resolve specialist recommendations into one Brief using the CLAUDE.md precedence rule.

1. Safety and consent veto everything.
2. Clinical overrides content.
3. Emotional can slow or pause (overriding behavioral); it cannot force a send.
4. Behavioral, financial and the rest fill in substance.
"""

from __future__ import annotations

from agents.base import URGENCY_RANK, Move, Recommendation, Urgency
from quarterback.brief import Brief
from quarterback.twin import PatientTwin

VETO_AGENTS = {"safety", "consent"}
ESCALATION_FLAGS = {"needs_clinician", "needs_human", "adverse_event", "distress", "complaint"}


def resolve(recs: list[Recommendation], twin: PatientTwin, default_move: Move) -> Brief:
    by = {r.agent: r for r in recs}
    provenance = [r.agent for r in recs]
    brief = Brief(
        move=default_move,
        channel=twin.channel_preference,
        audience=twin.decision_maker,
        language=twin.language,
        reading_level=twin.reading_level,
        provenance=provenance,
    )
    brief.flags = sorted({f for r in recs for f in r.flags})

    # 1. Safety and consent veto everything.
    vetoes = [r for r in recs if r.agent in VETO_AGENTS and r.veto]
    if vetoes:
        brief.vetoed_by = [r.agent for r in vetoes]
        brief.move = Move.wait
        brief.wait_reason = "; ".join(r.veto_reason or f"{r.agent} veto" for r in vetoes)
        brief.wait_hours = max((r.wait_hours or 0) for r in vetoes) or None
    consent = by.get("consent")
    if consent and consent.channel:
        brief.channel = consent.channel

    escalation = by.get("escalation")
    needs_human = escalation is not None and escalation.suggested_move == Move.escalate
    if needs_human or (ESCALATION_FLAGS & set(brief.flags) and escalation is None):
        brief.move = Move.escalate
        brief.escalate = True
        brief.escalate_reason = (
            escalation.address if escalation and escalation.address else ", ".join(brief.flags)
        )
        return brief
    if brief.vetoed_by:
        return brief

    # 2. Clinical overrides content: its brief and gap are always carried; the topic is the
    # most urgent of clinical, financial and behavioral, ties going to clinical.
    clinical = by.get("clinical")
    if clinical:
        brief.clinical_brief = clinical.clinical_brief
    topic_order = ["clinical", "financial", "caregiver", "behavioral"]
    candidates = [by[a] for a in topic_order if a in by and by[a].address]
    if candidates:
        top = max(candidates, key=lambda r: (URGENCY_RANK[r.urgency], -topic_order.index(r.agent)))
        brief.what_to_say = top.address
        if top.claim_context:
            brief.claim_context = top.claim_context
        others = [r.address for r in candidates if r is not top and r.agent == "clinical"]
        if others:
            brief.what_to_say += f" Also keep accurate: {others[0]}"
    if clinical and clinical.claim_context and brief.claim_context == "education":
        brief.claim_context = clinical.claim_context

    # 4 (before 3 so emotional can override). Behavioral and others fill in substance.
    behavioral = by.get("behavioral")
    if behavioral:
        brief.framing = behavioral.framing or brief.framing
        brief.tone = behavioral.tone or brief.tone
        if behavioral.video_suggested is not None:
            brief.video_needed = behavioral.video_suggested
    caregiver = by.get("caregiver")
    if caregiver and caregiver.audience:
        brief.audience = caregiver.audience
    language = by.get("language")
    if language:
        brief.script_constraints.extend(language.script_constraints)
        if language.video_suggested:
            brief.video_needed = True
    for r in recs:
        if r.agent not in {"language"}:
            brief.script_constraints.extend(c for c in r.script_constraints if c)

    # 3. Emotional can slow or pause, and its tone wins over behavioral's.
    emotional = by.get("emotional")
    if emotional:
        if emotional.tone:
            brief.tone = emotional.tone
        if emotional.suggested_move == Move.wait and brief.move == Move.send:
            brief.move = Move.wait
            brief.wait_hours = emotional.wait_hours or 24
            brief.wait_reason = f"emotional: {emotional.address or 'slow down'}"

    if any(r.urgency == Urgency.high for r in recs) and brief.move == Move.wait:
        # High urgency never overrides a pause; it only shortens the wait.
        brief.wait_hours = min(brief.wait_hours or 24, 24)
    brief.script_constraints = list(dict.fromkeys(brief.script_constraints))
    return brief
