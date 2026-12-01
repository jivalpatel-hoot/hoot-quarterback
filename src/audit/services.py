"""What the audit router and dashboard need, gathered in one place."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fastapi import HTTPException, Request

from audit.review import AccountSettingsStore, ReviewService, ReviewStore
from quarterback.twin import PatientTwin
from tools.records import DecisionLogStore, DecisionRecord, EscalationStore
from tools.state_store import StateStore


@dataclass
class AuditServices:
    store: StateStore
    decisions: DecisionLogStore
    escalations: EscalationStore
    review_queue: ReviewStore
    account_settings: AccountSettingsStore
    review: ReviewService


def services(request: Request) -> AuditServices:
    svc = getattr(request.app.state, "audit", None)
    if svc is None:
        raise HTTPException(503, "audit services not running")
    return svc


def timeline(twin: PatientTwin, decisions: list[DecisionRecord]) -> list[dict[str, Any]]:
    """Every touch and every decision for one patient, oldest first."""
    entries: list[tuple[datetime, int, dict[str, Any]]] = []
    for t in twin.history:
        entries.append(
            (
                t.timestamp,
                0,
                {
                    "at": t.timestamp.isoformat(),
                    "type": "touch",
                    "direction": t.direction.value,
                    "kind": t.kind.value,
                    "channel": t.channel.value if t.channel else None,
                    "text": t.text,
                    "watch_pct": t.watch_pct,
                    "content_ref": t.content_ref,
                    "agent_provenance": t.agent_provenance,
                    "claims_used": t.claims_used,
                    "approved_by_hooks": t.approved_by_hooks,
                },
            )
        )
    for d in decisions:
        entries.append(
            (
                d.created_at,
                1,
                {
                    "at": d.created_at.isoformat(),
                    "type": "decision",
                    "decision_id": d.decision_id,
                    "signal_kind": d.signal_kind,
                    "signal_id": d.signal_id,
                    "agents_consulted": d.agents_consulted,
                    "recommendations": d.recommendations,
                    "prediction": d.prediction,
                    "brief": d.brief,
                    "move": d.move,
                    "outcome": d.outcome,
                    "hook_results": d.hook_results,
                    "action": d.action,
                    "escalation_id": d.escalation_id,
                    "error": d.error,
                    "dry_run": d.dry_run,
                },
            )
        )
    entries.sort(key=lambda e: (e[0], e[1]))
    return [e[2] for e in entries]
