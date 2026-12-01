"""Review mode and escalation resolution.

When review mode is on for an account, every outbound action is held in the review queue after
passing the hooks. A person approves (optionally editing the text), or rejects it. Approval runs
every hook again on the final text before anything is dispatched, so an edit can never bypass
the guardrails. The safe holding message after a hard stop is pre-approved text and is not held.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import Engine, insert, select, update

from hooks.base import HookContext, PipelineResult
from hooks.pipeline import run_hooks
from quarterback.actions import ProposedAction
from quarterback.config import Settings
from quarterback.content import ContentRepo
from quarterback.dispatch import Dispatcher
from quarterback.twin import PatientTwin, Stage, utcnow
from tools.db import account_settings, review_queue
from tools.llm import LLM
from tools.records import DecisionLogStore, DecisionRecord, EscalationStore
from tools.state_store import StateStore

ReviewStatus = Literal["pending", "sent", "dry_run", "deferred", "rejected", "blocked", "failed"]


class ReviewItem(BaseModel):
    item_id: str
    patient_id: str
    account_id: str
    status: ReviewStatus = "pending"
    created_at: datetime = Field(default_factory=utcnow)
    decided_at: datetime | None = None
    decided_by: str | None = None
    action: dict[str, Any]
    hook_outcomes: list[dict[str, Any]] = Field(default_factory=list)
    edited_body: str | None = None
    note: str | None = None


class AccountSettingsStore:
    def __init__(self, engine: Engine, content: ContentRepo) -> None:
        self.engine = engine
        self.content = content

    def review_mode(self, account_id: str) -> bool:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(account_settings.c.review_mode).where(
                    account_settings.c.account_id == account_id
                )
            ).first()
        if row is not None:
            return bool(row.review_mode)
        return self.content.account(account_id).review_mode

    def set_review_mode(self, account_id: str, on: bool, by: str) -> None:
        values = {"review_mode": on, "updated_at": utcnow(), "updated_by": by}
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(account_settings.c.account_id).where(
                    account_settings.c.account_id == account_id
                )
            ).first()
            if exists:
                conn.execute(
                    update(account_settings)
                    .where(account_settings.c.account_id == account_id)
                    .values(**values)
                )
            else:
                conn.execute(insert(account_settings).values(account_id=account_id, **values))


class ReviewStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def add(self, item: ReviewItem) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                insert(review_queue).values(
                    item_id=item.item_id,
                    patient_id=item.patient_id,
                    account_id=item.account_id,
                    status=item.status,
                    created_at=item.created_at,
                    decided_at=item.decided_at,
                    data=item.model_dump(mode="json"),
                )
            )

    def save(self, item: ReviewItem) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(review_queue)
                .where(review_queue.c.item_id == item.item_id)
                .values(
                    status=item.status,
                    decided_at=item.decided_at,
                    data=item.model_dump(mode="json"),
                )
            )

    def get(self, item_id: str) -> ReviewItem | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(review_queue.c.data).where(review_queue.c.item_id == item_id)
            ).first()
        return ReviewItem.model_validate(row.data) if row else None

    def list(
        self, status: str | None = "pending", account_id: str | None = None
    ) -> list[ReviewItem]:
        query = select(review_queue.c.data).order_by(review_queue.c.created_at)
        if status:
            query = query.where(review_queue.c.status == status)
        if account_id:
            query = query.where(review_queue.c.account_id == account_id)
        with self.engine.connect() as conn:
            return [ReviewItem.model_validate(r.data) for r in conn.execute(query)]


class ReviewGate:
    """The orchestrator's view of review mode."""

    def __init__(self, settings_store: AccountSettingsStore, queue: ReviewStore) -> None:
        self.settings_store = settings_store
        self.queue = queue

    def review_mode(self, account_id: str) -> bool:
        return self.settings_store.review_mode(account_id)

    def hold(self, twin: PatientTwin, action: ProposedAction, pipeline: PipelineResult) -> str:
        item = ReviewItem(
            item_id=f"rev_{uuid.uuid4().hex[:16]}",
            patient_id=twin.patient_id,
            account_id=twin.account_id,
            action=action.model_dump(mode="json"),
            hook_outcomes=[o.model_dump() for o in pipeline.outcomes],
        )
        self.queue.add(item)
        return item.item_id


class ReviewError(RuntimeError):
    pass


class ReviewService:
    """Approve, edit, reject, and resolve escalations from the dashboard or CLI."""

    def __init__(
        self,
        *,
        settings: Settings,
        store: StateStore,
        queue: ReviewStore,
        escalations: EscalationStore,
        decisions: DecisionLogStore,
        content: ContentRepo,
        llm: LLM,
        dispatcher: Dispatcher,
        dry_run: bool = False,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.settings = settings
        self.store = store
        self.queue = queue
        self.escalations = escalations
        self.decisions = decisions
        self.content = content
        self.llm = llm
        self.dispatcher = dispatcher
        self.dry_run = dry_run
        self.clock = clock

    def _ctx(self, twin: PatientTwin, now: datetime) -> HookContext:
        return HookContext(
            settings=self.settings,
            llm=self.llm,
            now=now,
            account=self.content.account(twin.account_id),
            claims=self.content.claims(twin.account_id),
        )

    def _pending(self, item_id: str) -> ReviewItem:
        item = self.queue.get(item_id)
        if item is None:
            raise ReviewError("no such review item")
        if item.status != "pending":
            raise ReviewError(f"item already {item.status}")
        return item

    async def approve(
        self, item_id: str, reviewer: str, edited_body: str | None = None
    ) -> ReviewItem:
        item = await asyncio.to_thread(self._pending, item_id)
        now = self.clock()
        twin = await asyncio.to_thread(self.store.get_twin, item.patient_id)
        action = ProposedAction.model_validate(item.action)
        updates: dict[str, Any] = {
            "send_at": None,
            "agent_provenance": [*action.agent_provenance, f"reviewer:{reviewer}"],
        }
        if edited_body is not None and edited_body.strip() != action.body.strip():
            updates["body"] = edited_body.strip()
            item.edited_body = edited_body.strip()
        action = action.model_copy(update=updates)

        pipeline = await run_hooks(twin, action, self._ctx(twin, now))
        item.decided_at, item.decided_by = now, reviewer
        item.hook_outcomes = [o.model_dump() for o in pipeline.outcomes]
        dispatch = None
        if not pipeline.allowed:
            item.status = "blocked"
            item.note = f"{pipeline.blocked_by}: {pipeline.reason}"
        elif pipeline.action.send_at and pipeline.action.send_at > now + timedelta(minutes=1):
            twin.pending_action = pipeline.action.model_dump(mode="json")
            twin.timer_at = pipeline.action.send_at
            twin.timer_reason = "pending_action"
            item.status = "deferred"
        item.action = pipeline.action.model_dump(mode="json")

        twin = await asyncio.to_thread(self.store.save_twin, twin)
        if item.status == "pending":
            dispatch = await self.dispatcher.dispatch(pipeline.action, self.dry_run)
            item.status = dispatch.status
            if dispatch.error:
                item.note = dispatch.error
        await asyncio.to_thread(self.queue.save, item)
        await asyncio.to_thread(
            self.decisions.write,
            DecisionRecord(
                decision_id=f"dec_{uuid.uuid4().hex[:16]}",
                patient_id=twin.patient_id,
                account_id=twin.account_id,
                signal_id=f"review:{item.item_id}",
                signal_kind="review_approval",
                created_at=now,
                agents_consulted=[f"reviewer:{reviewer}"],
                move="send",
                outcome=item.status,
                hook_results=item.hook_outcomes,
                action=item.action,
                hoot_message_id=dispatch.hoot_message_id if dispatch else None,
                dry_run=self.dry_run,
                error=item.note if item.status in ("blocked", "failed") else None,
            ),
        )
        return item

    async def reject(self, item_id: str, reviewer: str, note: str = "") -> ReviewItem:
        item = await asyncio.to_thread(self._pending, item_id)
        now = self.clock()
        item.status = "rejected"
        item.decided_at, item.decided_by, item.note = now, reviewer, note or None
        await asyncio.to_thread(self.queue.save, item)
        await asyncio.to_thread(
            self.decisions.write,
            DecisionRecord(
                decision_id=f"dec_{uuid.uuid4().hex[:16]}",
                patient_id=item.patient_id,
                account_id=item.account_id,
                signal_id=f"review:{item.item_id}",
                signal_kind="review_rejection",
                created_at=now,
                agents_consulted=[f"reviewer:{reviewer}"],
                move="wait",
                outcome="rejected",
                action=item.action,
                error=note or None,
            ),
        )
        return item

    async def resolve_escalation(
        self, escalation_id: str, reviewer: str, note: str = "", resume_in_minutes: int = 5
    ) -> PatientTwin:
        """Close an escalation, write it back to the twin, and resume the journey."""
        esc = await asyncio.to_thread(self.escalations.get, escalation_id)
        if esc is None:
            raise ReviewError("no such escalation")
        if esc.resolved_at is not None:
            raise ReviewError("escalation already resolved")
        now = self.clock()
        twin = await asyncio.to_thread(self.store.get_twin, esc.patient_id)
        esc.resolved_at = now
        esc.resolution_note = f"{reviewer}: {note}".strip(": ")
        if twin.open_escalation and twin.open_escalation.escalation_id == escalation_id:
            twin.open_escalation = None
            twin.last_escalation_resolved_at = now
            if twin.stage == Stage.escalated:
                twin.stage = esc.resume_stage or Stage.deciding
                if twin.stage == Stage.escalated:
                    twin.stage = Stage.deciding
            if twin.consent.opted_out_at is None:
                twin.timer_at = now + timedelta(minutes=resume_in_minutes)
                twin.timer_reason = "escalation_resolved"
        twin = await asyncio.to_thread(self.store.save_twin, twin)
        await asyncio.to_thread(self.escalations.save, esc)
        return twin
