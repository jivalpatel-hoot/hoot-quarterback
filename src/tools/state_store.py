"""Postgres-backed store for patient twins.

The twin lives in a JSONB column; patient_id, account_id, stage, timer_at and updated_at are
also stored as indexed columns. Writes use optimistic locking on updated_at.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import Engine, and_, insert, select, update

from quarterback.twin import PatientTwin, Stage, TouchRecord, utcnow
from tools.db import twins


class TwinNotFoundError(KeyError):
    pass


class StaleTwinError(RuntimeError):
    """Raised when a save is based on an out-of-date copy of the twin."""


class TwinExistsError(RuntimeError):
    pass


_TIMER_EXCLUDED = (Stage.completed.value, Stage.escalated.value)


class StateStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def create_twin(self, twin: PatientTwin) -> PatientTwin:
        now = utcnow()
        twin = twin.model_copy(update={"created_at": now, "updated_at": now})
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(twins.c.patient_id).where(twins.c.patient_id == twin.patient_id)
            ).first()
            if exists:
                raise TwinExistsError(twin.patient_id)
            conn.execute(insert(twins).values(**self._row(twin)))
        return twin

    def get_twin(self, patient_id: str) -> PatientTwin:
        with self.engine.connect() as conn:
            row = conn.execute(select(twins.c.data).where(twins.c.patient_id == patient_id)).first()
        if row is None:
            raise TwinNotFoundError(patient_id)
        return PatientTwin.model_validate(row.data)

    def save_twin(self, twin: PatientTwin) -> PatientTwin:
        """Save a twin that was read earlier. Fails if anyone saved it since that read.

        The caller's twin.updated_at is the version it read. On success the returned twin
        carries the new version.
        """
        expected = twin.updated_at
        new_version = max(utcnow(), expected + timedelta(microseconds=1))
        saved = twin.model_copy(update={"updated_at": new_version})
        with self.engine.begin() as conn:
            result = conn.execute(
                update(twins)
                .where(and_(twins.c.patient_id == twin.patient_id, twins.c.updated_at == expected))
                .values(**self._row(saved))
            )
            if result.rowcount != 1:
                exists = conn.execute(
                    select(twins.c.patient_id).where(twins.c.patient_id == twin.patient_id)
                ).first()
                if exists is None:
                    raise TwinNotFoundError(twin.patient_id)
                raise StaleTwinError(twin.patient_id)
        return saved

    def list_due_for_timer(self, now: datetime) -> list[PatientTwin]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(twins.c.data)
                .where(and_(twins.c.timer_at.is_not(None), twins.c.timer_at <= now))
                .where(twins.c.stage.not_in(_TIMER_EXCLUDED))
                .order_by(twins.c.timer_at)
            ).all()
        return [PatientTwin.model_validate(r.data) for r in rows]

    def append_touch(self, patient_id: str, touch: TouchRecord, retries: int = 3) -> PatientTwin:
        for _ in range(retries):
            twin = self.get_twin(patient_id)
            twin.history.append(touch)
            try:
                return self.save_twin(twin)
            except StaleTwinError:
                continue
        raise StaleTwinError(patient_id)

    def list_twins(
        self, account_id: str | None = None, stage: Stage | None = None, limit: int = 500
    ) -> list[PatientTwin]:
        query = select(twins.c.data).order_by(twins.c.updated_at.desc()).limit(limit)
        if account_id:
            query = query.where(twins.c.account_id == account_id)
        if stage:
            query = query.where(twins.c.stage == stage.value)
        with self.engine.connect() as conn:
            rows = conn.execute(query).all()
        return [PatientTwin.model_validate(r.data) for r in rows]

    @staticmethod
    def _row(twin: PatientTwin) -> dict[str, object]:
        return {
            "patient_id": twin.patient_id,
            "account_id": twin.account_id,
            "stage": twin.stage.value,
            "timer_at": twin.timer_at,
            "created_at": twin.created_at,
            "updated_at": twin.updated_at,
            "data": twin.model_dump(mode="json"),
        }
