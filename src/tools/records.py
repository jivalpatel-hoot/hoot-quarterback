"""Stores for the decision log and escalations. Rows contain PHI; never log their data."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import Engine, insert, select, update

from quarterback.twin import Escalation, utcnow
from tools.db import decision_log, escalations


class DecisionRecord(BaseModel):
    decision_id: str
    patient_id: str
    account_id: str
    signal_id: str
    signal_kind: str
    signal: dict[str, Any] | None = Field(default=None, description="Full signal, for replay")
    created_at: datetime = Field(default_factory=utcnow)
    agents_consulted: list[str] = Field(default_factory=list)
    recommendations: list[dict[str, Any]] = Field(default_factory=list)
    prediction: dict[str, Any] = Field(default_factory=dict)
    brief: dict[str, Any] | None = None
    move: str
    outcome: str = Field(description="sent, dry_run, held_for_review, deferred, blocked, none")
    hook_results: list[dict[str, Any]] = Field(default_factory=list)
    action: dict[str, Any] | None = None
    escalation_id: str | None = None
    hoot_message_id: str | None = None
    dry_run: bool = False
    error: str | None = None


class DecisionLogStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def write(self, record: DecisionRecord) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                insert(decision_log).values(
                    decision_id=record.decision_id,
                    patient_id=record.patient_id,
                    account_id=record.account_id,
                    signal_id=record.signal_id,
                    signal_kind=record.signal_kind,
                    move=record.move,
                    outcome=record.outcome,
                    created_at=record.created_at,
                    data=record.model_dump(mode="json"),
                )
            )

    def for_patient(self, patient_id: str) -> list[DecisionRecord]:
        query = (
            select(decision_log.c.data)
            .where(decision_log.c.patient_id == patient_id)
            .order_by(decision_log.c.created_at)
        )
        with self.engine.connect() as conn:
            return [DecisionRecord.model_validate(r.data) for r in conn.execute(query)]

    def for_account(self, account_id: str, limit: int = 10_000) -> list[DecisionRecord]:
        query = (
            select(decision_log.c.data)
            .where(decision_log.c.account_id == account_id)
            .order_by(decision_log.c.created_at)
            .limit(limit)
        )
        with self.engine.connect() as conn:
            return [DecisionRecord.model_validate(r.data) for r in conn.execute(query)]


class EscalationStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def create(self, esc: Escalation) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                insert(escalations).values(
                    escalation_id=esc.escalation_id,
                    patient_id=esc.patient_id,
                    account_id=esc.account_id,
                    created_at=esc.created_at,
                    resolved_at=esc.resolved_at,
                    data=esc.model_dump(mode="json"),
                )
            )

    def save(self, esc: Escalation) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(escalations)
                .where(escalations.c.escalation_id == esc.escalation_id)
                .values(resolved_at=esc.resolved_at, data=esc.model_dump(mode="json"))
            )

    def get(self, escalation_id: str) -> Escalation | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(escalations.c.data).where(escalations.c.escalation_id == escalation_id)
            ).first()
        return Escalation.model_validate(row.data) if row else None

    def list(self, account_id: str | None = None, open_only: bool = True) -> list[Escalation]:
        query = select(escalations.c.data).order_by(escalations.c.created_at.desc())
        if account_id:
            query = query.where(escalations.c.account_id == account_id)
        if open_only:
            query = query.where(escalations.c.resolved_at.is_(None))
        with self.engine.connect() as conn:
            return [Escalation.model_validate(r.data) for r in conn.execute(query)]
