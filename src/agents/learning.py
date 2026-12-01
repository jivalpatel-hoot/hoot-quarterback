"""Learning (stub): records every decision and outcome for a later version to learn from."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from sqlalchemy import Engine, insert, select

from quarterback.twin import PatientTwin
from tools.db import learning_records
from tools.records import DecisionRecord

OUTCOME_SIGNALS = {"reply", "watch_event", "opt_out", "delivery_status"}


class LearningRecorder:
    name = "learning"

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    async def observe(self, record: DecisionRecord, twin: PatientTwin) -> None:
        await asyncio.to_thread(self._write, record, twin)

    def _write(self, record: DecisionRecord, twin: PatientTwin) -> None:
        brief = record.brief or {}
        rows: list[dict[str, Any]] = []
        if record.signal_kind in OUTCOME_SIGNALS:
            rows.append(
                self._row(
                    record,
                    "outcome",
                    {
                        "signal_kind": record.signal_kind,
                        "follows_decision_id": self._last_decision_id(record.patient_id),
                        "watch_pct": twin.history[-1].watch_pct if twin.history else None,
                    },
                )
            )
        rows.append(
            self._row(
                record,
                "decision",
                {
                    "decision_id": record.decision_id,
                    "move": record.move,
                    "outcome": record.outcome,
                    "agents": record.agents_consulted,
                    "framing": brief.get("framing"),
                    "tone": brief.get("tone"),
                    "video_needed": brief.get("video_needed"),
                    "claim_context": brief.get("claim_context"),
                    "stage": twin.stage.value,
                    "language": twin.language,
                    "decision_maker": twin.decision_maker.value,
                    "scores": twin.scores.values(),
                    "predicted_dropoff": twin.predicted_dropoff,
                },
            )
        )
        with self.engine.begin() as conn:
            conn.execute(insert(learning_records), rows)

    @staticmethod
    def _row(record: DecisionRecord, kind: str, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "record_id": f"lr_{uuid.uuid4().hex[:16]}",
            "patient_id": record.patient_id,
            "account_id": record.account_id,
            "kind": kind,
            "created_at": record.created_at,
            "data": data,
        }

    def _last_decision_id(self, patient_id: str) -> str | None:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(learning_records.c.data)
                .where(learning_records.c.patient_id == patient_id)
                .where(learning_records.c.kind == "decision")
                .order_by(learning_records.c.created_at.desc())
                .limit(1)
            ).all()
        return rows[0].data.get("decision_id") if rows else None

    def records(self, patient_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(learning_records.c.kind, learning_records.c.data)
                .where(learning_records.c.patient_id == patient_id)
                .order_by(learning_records.c.created_at, learning_records.c.kind.desc())
            ).all()
        return [{"kind": r.kind, **r.data} for r in rows]
