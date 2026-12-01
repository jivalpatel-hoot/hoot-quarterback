"""The quarterback decision loop.

On every Signal:
1. load the twin (or create it on enrollment)
2. update it from the signal
3. predict drop-off on the patient's persistent Agent SDK session
4. choose which specialists to consult
5. consult them in parallel
6. resolve their recommendations into one Brief by precedence
7. make exactly one move: send, wait, act, escalate
8. save the twin and write a DecisionLog row

Sends always pass the hooks. dry_run does everything except the Hoot call.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from agents.base import Agent, Move, Recommendation
from agents.registry import select_agents
from hooks.base import HookContext, PipelineResult
from hooks.hard_stop import HardStopFinding, classify_inbound, make_escalation
from hooks.pipeline import run_hooks
from quarterback.actions import ProposedAction
from quarterback.brief import Brief
from quarterback.compose import Composer
from quarterback.config import Settings
from quarterback.content import ContentRepo
from quarterback.dispatch import Dispatcher, DispatchResult
from quarterback.notifier import Notifier
from quarterback.resolver import resolve
from quarterback.session import HeuristicPredictor, Predictor
from quarterback.signals import Signal, SignalKind
from quarterback.twin import (
    Channel,
    Direction,
    Escalation,
    PatientTwin,
    ScoreName,
    Stage,
    TouchKind,
    TouchRecord,
    utcnow,
)
from quarterback.update import apply_signal, twin_from_enrollment
from tools.llm import LLM
from tools.records import DecisionLogStore, DecisionRecord, EscalationStore
from tools.state_store import StaleTwinError, StateStore, TwinNotFoundError

log = logging.getLogger(__name__)

RECENT_SIGNAL_MEMORY = 50
FOLLOW_UP_HOURS = 48
HIGH_RISK_FOLLOW_UP_HOURS = 24
BLOCKED_RETRY_HOURS = 24
REVISABLE_BLOCKS = {"claims_hook", "phi_channel_hook"}
DEFER_GRACE = timedelta(minutes=1)


class ReviewGate(Protocol):
    """Review mode (Prompt 8). Returns True if the action was held for a person to review."""

    def review_mode(self, account_id: str) -> bool: ...

    def hold(self, twin: PatientTwin, action: ProposedAction, pipeline: PipelineResult) -> str: ...


class ConversationScreen(Protocol):
    async def screen(self, twin: PatientTwin, ctx: HookContext) -> HardStopFinding | None: ...


class DecisionObserver(Protocol):
    async def observe(self, record: DecisionRecord, twin: PatientTwin) -> None: ...


@dataclass
class OrchestratorDeps:
    settings: Settings
    store: StateStore
    decisions: DecisionLogStore
    escalations: EscalationStore
    llm: LLM
    content: ContentRepo
    agents: dict[str, Agent]
    composer: Composer
    dispatcher: Dispatcher
    notifier: Notifier
    predictor: Predictor = field(default_factory=HeuristicPredictor)
    review: ReviewGate | None = None
    conversation: ConversationScreen | None = None
    observers: list[DecisionObserver] = field(default_factory=list)
    clock: Callable[[], datetime] = utcnow


@dataclass
class WakeState:
    """Everything decided during one wake, for the decision log."""

    signal: Signal
    now: datetime
    agents: list[str] = field(default_factory=list)
    recs: list[Recommendation] = field(default_factory=list)
    prediction: dict[str, object] = field(default_factory=dict)
    brief: Brief | None = None
    move: Move = Move.wait
    outcome: str = "none"
    pipeline: PipelineResult | None = None
    action: ProposedAction | None = None
    escalation: Escalation | None = None
    to_dispatch: ProposedAction | None = None
    error: str | None = None


def default_move_for(twin: PatientTwin, signal: Signal) -> Move:
    if signal.kind == SignalKind.opt_out:
        return Move.act
    if twin.stage in (Stage.paused, Stage.completed) and signal.kind != SignalKind.reply:
        return Move.wait
    if signal.kind in (SignalKind.enrollment, SignalKind.reply, SignalKind.timer):
        return Move.send
    if signal.kind == SignalKind.watch_event:
        return Move.send if float(signal.payload.get("watch_pct") or 0) >= 80 else Move.wait
    return Move.wait


class Orchestrator:
    def __init__(self, deps: OrchestratorDeps, dry_run: bool | None = None) -> None:
        self.d = deps
        self.dry_run = deps.settings.dry_run if dry_run is None else dry_run
        self._locks: dict[str, asyncio.Lock] = {}

    # Entry point ----------------------------------------------------------------------------

    async def handle(self, signal: Signal) -> DecisionRecord | None:
        lock = self._locks.setdefault(signal.patient_id, asyncio.Lock())
        async with lock:
            for attempt in (1, 2):
                try:
                    return await self._handle(signal)
                except StaleTwinError:
                    if attempt == 2:
                        raise
                    log.info("stale twin; retrying wake", extra=signal.log_fields())
        return None

    async def _handle(self, signal: Signal) -> DecisionRecord | None:
        now = self.d.clock()
        twin = self._load_or_create(signal, now)
        if twin is None:
            return None
        if signal.signal_id in twin.recent_signal_ids:
            log.info("duplicate signal ignored", extra=signal.log_fields())
            return None
        twin.recent_signal_ids = [*twin.recent_signal_ids, signal.signal_id][-RECENT_SIGNAL_MEMORY:]

        state = WakeState(signal=signal, now=now)
        apply_signal(twin, signal, now)
        ctx = self._hook_ctx(twin, now)

        if signal.kind == SignalKind.timer and twin.pending_action:
            await self._send_pending(twin, state, ctx)
        elif signal.kind == SignalKind.reply and await self._reply_hard_stop(twin, state, ctx):
            pass
        else:
            await self._decide_and_move(twin, state, ctx)

        saved = await asyncio.to_thread(self.d.store.save_twin, twin)
        if state.escalation is not None:
            await self._record_escalation(state.escalation)

        dispatch: DispatchResult | None = None
        if state.to_dispatch is not None:
            dispatch = await self.d.dispatcher.dispatch(state.to_dispatch, self.dry_run)
            state.outcome = dispatch.status
            if dispatch.status == "failed":
                state.error = dispatch.error
                saved.history.append(
                    TouchRecord(
                        timestamp=self.d.clock(),
                        direction=Direction.outbound,
                        kind=TouchKind.system_event,
                        content_ref=f"send_failed:{state.to_dispatch.action_id}",
                    )
                )
                saved = await asyncio.to_thread(self.d.store.save_twin, saved)

        record = self._record(saved, state, dispatch)
        await asyncio.to_thread(self.d.decisions.write, record)
        for observer in self.d.observers:
            try:
                await observer.observe(record, saved)
            except Exception:
                log.exception("decision observer failed", extra={"patient_id": saved.patient_id})
        return record

    # Steps ------------------------------------------------------------------------------------

    def _load_or_create(self, signal: Signal, now: datetime) -> PatientTwin | None:
        try:
            return self.d.store.get_twin(signal.patient_id)
        except TwinNotFoundError:
            if signal.kind != SignalKind.enrollment:
                log.warning("signal for unknown patient dropped", extra=signal.log_fields())
                return None
        twin = twin_from_enrollment(signal, now)
        return self.d.store.create_twin(twin)

    def _hook_ctx(self, twin: PatientTwin, now: datetime, record: bool = True) -> HookContext:
        return HookContext(
            settings=self.d.settings,
            llm=self.d.llm,
            now=now,
            account=self.d.content.account(twin.account_id),
            claims=self.d.content.claims(twin.account_id),
            record=record,
        )

    async def _reply_hard_stop(self, twin: PatientTwin, state: WakeState, ctx: HookContext) -> bool:
        """Screen a reply before any specialist sees it. True if it escalated."""
        if twin.open_escalation is not None:
            return False
        if self.d.conversation is not None:
            finding = await self.d.conversation.screen(twin, ctx)
        else:
            inbound = twin.unanswered_inbound()
            finding = (
                await classify_inbound(inbound.text, ctx) if inbound and inbound.text else None
            )
        if finding is None or not finding.triggered:
            return False
        esc = make_escalation(twin, finding.categories, ctx)
        await self._escalate(twin, state, ctx, esc, holding_channel=_signal_channel(state.signal))
        return True

    async def _decide_and_move(self, twin: PatientTwin, state: WakeState, ctx: HookContext) -> None:
        signal, now = state.signal, state.now
        if twin.open_escalation is not None:
            # A person owns this patient until the escalation is resolved.
            state.move = Move.wait
            state.outcome = "escalation_open"
            return

        result = await self.d.predictor.predict(twin, signal)
        twin.predicted_dropoff = result.prediction.predicted_dropoff
        if result.session_id:
            twin.agent_session_id = result.session_id
        state.prediction = result.prediction.model_dump()

        state.agents = select_agents(twin, signal, now)
        state.recs = await self._consult(twin, signal, state.agents)
        self._apply_scores(twin, state.recs, now)
        twin.scores_at_last_wake = twin.scores.values()

        brief = resolve(state.recs, twin, default_move_for(twin, signal))
        annotate_moment(brief, twin, signal)
        state.brief = brief
        state.move = brief.move

        if brief.move == Move.escalate:
            esc = self._escalation_from_brief(twin, brief, state.recs, ctx)
            await self._escalate(twin, state, ctx, esc, holding_channel=None)
        elif brief.move == Move.wait:
            self._wait(twin, state, brief.wait_hours, brief.wait_reason or "wait")
        elif brief.move == Move.act:
            state.outcome = "acted"
        else:
            await self._send(twin, state, ctx, brief)

    async def _consult(
        self, twin: PatientTwin, signal: Signal, names: list[str]
    ) -> list[Recommendation]:
        first = [n for n in names if n != "escalation" and n in self.d.agents]
        question = _question_for(signal)
        results = await asyncio.gather(
            *(self.d.agents[n].advise(twin, question, signal) for n in first),
            return_exceptions=True,
        )
        recs: list[Recommendation] = []
        for name, res in zip(first, results, strict=True):
            if isinstance(res, BaseException):
                log.warning(
                    "agent failed",
                    extra={
                        "agent": name,
                        "patient_id": twin.patient_id,
                        "error_type": type(res).__name__,
                    },
                )
                recs.append(Recommendation(agent=name, flags=[f"agent_error:{name}"], confidence=0))
            else:
                recs.append(res)
        if "escalation" in names and "escalation" in self.d.agents:
            flags = sorted({f for r in recs for f in r.flags})
            q = f"{question} Flags from other agents: {', '.join(flags) or 'none'}."
            try:
                recs.append(await self.d.agents["escalation"].advise(twin, q, signal))
            except Exception as exc:
                log.warning(
                    "escalation agent failed",
                    extra={"patient_id": twin.patient_id, "error_type": type(exc).__name__},
                )
        return recs

    def _apply_scores(self, twin: PatientTwin, recs: list[Recommendation], now: datetime) -> None:
        for rec in recs:
            agent = self.d.agents.get(rec.agent)
            dimension: ScoreName | None = agent.dimension if agent else None
            if dimension and rec.score is not None:
                twin.scores.set(dimension, rec.score, rec.score_reason or rec.agent, now)

    async def _send(
        self, twin: PatientTwin, state: WakeState, ctx: HookContext, brief: Brief
    ) -> None:
        feedback: str | None = None
        for attempt in (1, 2):
            try:
                action = await self.d.composer.compose(brief, twin, state.signal, feedback)
            except Exception as exc:
                log.error(
                    "compose failed",
                    extra={"patient_id": twin.patient_id, "error_type": type(exc).__name__},
                )
                state.error = f"compose failed: {type(exc).__name__}"
                self._wait(twin, state, BLOCKED_RETRY_HOURS, "compose failed", outcome="blocked")
                return
            state.action = action
            # In review mode the touch is recorded when a person approves, not now.
            review = self.d.review is not None and self.d.review.review_mode(twin.account_id)
            pipeline = await run_hooks(
                twin, action, self._hook_ctx(twin, state.now, record=not review)
            )
            state.pipeline = pipeline
            if pipeline.allowed:
                break
            if pipeline.escalation is not None:
                await self._escalate(
                    twin,
                    state,
                    ctx,
                    pipeline.escalation,
                    holding_channel=_signal_channel(state.signal),
                )
                return
            if pipeline.blocked_by in REVISABLE_BLOCKS and attempt == 1:
                feedback = pipeline.reason
                continue
            state.error = f"blocked by {pipeline.blocked_by}: {pipeline.reason}"
            self._wait(
                twin,
                state,
                BLOCKED_RETRY_HOURS,
                f"blocked by {pipeline.blocked_by}",
                outcome="blocked",
            )
            return

        approved = pipeline.action
        state.action = approved
        deferred = is_deferred(approved, state.now)
        if review and self.d.review is not None:
            self.d.review.hold(twin, approved, pipeline)
            state.outcome = "held_for_review"
            self._follow_up(twin)
            return
        if deferred:
            twin.pending_action = approved.model_dump(mode="json")
            twin.timer_at = approved.send_at
            twin.timer_reason = "pending_action"
            state.outcome = "deferred"
            return
        state.to_dispatch = approved
        state.outcome = "sending"
        self._follow_up(twin)

    async def _send_pending(self, twin: PatientTwin, state: WakeState, ctx: HookContext) -> None:
        if twin.pending_action is None:
            return
        action = ProposedAction.model_validate(twin.pending_action)
        twin.pending_action = None
        action = action.model_copy(update={"send_at": None})
        state.move = Move.send
        state.action = action
        pipeline = await run_hooks(twin, action, ctx)
        state.pipeline = pipeline
        if pipeline.allowed:
            state.to_dispatch = pipeline.action
            state.outcome = "sending"
            self._follow_up(twin)
        elif pipeline.escalation is not None:
            await self._escalate(twin, state, ctx, pipeline.escalation, holding_channel=None)
        else:
            state.error = f"blocked by {pipeline.blocked_by}: {pipeline.reason}"
            self._wait(twin, state, BLOCKED_RETRY_HOURS, "pending send blocked", outcome="blocked")

    def _wait(
        self,
        twin: PatientTwin,
        state: WakeState,
        hours: float | None,
        reason: str,
        outcome: str = "waiting",
    ) -> None:
        state.move = Move.wait
        state.outcome = outcome
        no_timer = (
            state.signal.kind in (SignalKind.delivery_status, SignalKind.system) and not hours
        )
        if twin.stage in (Stage.paused, Stage.completed, Stage.escalated) or no_timer:
            return
        twin.timer_at = state.now + timedelta(hours=hours or FOLLOW_UP_HOURS)
        twin.timer_reason = reason

    def _follow_up(self, twin: PatientTwin) -> None:
        risk = max(twin.predicted_dropoff.values(), default=0.0)
        hours = HIGH_RISK_FOLLOW_UP_HOURS if risk >= 0.5 else FOLLOW_UP_HOURS
        twin.timer_at = self.d.clock() + timedelta(hours=hours)
        twin.timer_reason = "follow_up"

    def _escalation_from_brief(
        self, twin: PatientTwin, brief: Brief, recs: list[Recommendation], ctx: HookContext
    ) -> Escalation:
        categories = [f for f in brief.flags if not f.startswith("agent_error")] or ["needs_human"]
        esc = make_escalation(twin, categories, ctx)
        esc.reason = brief.escalate_reason or esc.reason
        rec = next((r for r in recs if r.agent == "escalation"), None)
        if rec:
            esc.handoff_note = rec.handoff_note or ""
            esc.assignee_role = rec.assignee_role or esc.assignee_role
        return esc

    async def _escalate(
        self,
        twin: PatientTwin,
        state: WakeState,
        ctx: HookContext,
        esc: Escalation,
        holding_channel: Channel | None,
    ) -> None:
        state.move = Move.escalate
        state.outcome = "escalated"
        if not esc.handoff_note:
            esc.handoff_note = await self._handoff_note(twin, esc)
        esc.resume_stage = twin.stage if twin.stage != Stage.escalated else esc.resume_stage
        twin.open_escalation = esc
        twin.stage = Stage.escalated
        twin.timer_at = None
        twin.timer_reason = None
        twin.pending_action = None
        state.escalation = esc

        if holding_channel is None:
            return
        account = ctx.account
        holding = ProposedAction(
            patient_id=twin.patient_id,
            account_id=twin.account_id,
            purpose="holding",
            channel=holding_channel,
            body=account.safe_holding_message,
            claim_context="any",
            agent_provenance=["escalation"],
        )
        pipeline = await run_hooks(twin, holding, ctx)
        state.pipeline = pipeline
        state.action = pipeline.action
        if pipeline.allowed and not is_deferred(pipeline.action, state.now):
            state.to_dispatch = pipeline.action
        elif pipeline.allowed:
            twin.pending_action = pipeline.action.model_dump(mode="json")
            twin.timer_at = pipeline.action.send_at
            twin.timer_reason = "pending_action"

    async def _handoff_note(self, twin: PatientTwin, esc: Escalation) -> str:
        agent = self.d.agents.get("escalation")
        handoff = getattr(agent, "handoff", None)
        if handoff is not None:
            try:
                return str(await handoff(twin, esc))
            except Exception as exc:
                log.warning(
                    "handoff note failed",
                    extra={"patient_id": twin.patient_id, "error_type": type(exc).__name__},
                )
        inbound = twin.last_inbound()
        lines = [
            f"Reason: {esc.reason}",
            f"Stage before escalation: {twin.stage.value}",
            f"Decision maker: {twin.decision_maker.value}; language: {twin.language}",
        ]
        if inbound and inbound.text:
            lines.append(f"Latest message ({inbound.timestamp:%Y-%m-%d %H:%M} UTC): {inbound.text}")
        return "\n".join(lines)

    async def _record_escalation(self, esc: Escalation) -> None:
        if await asyncio.to_thread(self.d.escalations.get, esc.escalation_id) is None:
            await asyncio.to_thread(self.d.escalations.create, esc)
            await self.d.notifier.notify(esc)

    def _record(
        self, twin: PatientTwin, state: WakeState, dispatch: DispatchResult | None
    ) -> DecisionRecord:
        action = state.to_dispatch or state.action
        return DecisionRecord(
            decision_id=f"dec_{uuid.uuid4().hex[:16]}",
            patient_id=twin.patient_id,
            account_id=twin.account_id,
            signal_id=state.signal.signal_id,
            signal_kind=state.signal.kind.value,
            signal=state.signal.model_dump(mode="json"),
            created_at=state.now,
            agents_consulted=state.agents,
            recommendations=[r.model_dump(mode="json") for r in state.recs],
            prediction=state.prediction,
            brief=state.brief.model_dump(mode="json") if state.brief else None,
            move=state.move.value,
            outcome=state.outcome,
            hook_results=[o.model_dump() for o in state.pipeline.outcomes]
            if state.pipeline
            else [],
            action=action.model_dump(mode="json") if action else None,
            escalation_id=state.escalation.escalation_id if state.escalation else None,
            hoot_message_id=dispatch.hoot_message_id if dispatch else None,
            dry_run=self.dry_run,
            error=state.error,
        )


def annotate_moment(brief: Brief, twin: PatientTwin, signal: Signal) -> None:
    """Tag common moments so Studio can reuse a pre-rendered variant.

    Replies are always patient specific. A welcome is a reusable video from the doctor.
    """
    if signal.kind == SignalKind.reply:
        brief.patient_specific = True
        return
    if signal.kind == SignalKind.enrollment:
        brief.moment = "welcome"
        brief.video_needed = True
        brief.patient_specific = False
        brief.claim_context = "welcome"
    elif signal.kind == SignalKind.timer and twin.stage == Stage.started:
        brief.moment = "first_dose_reminder"
        brief.patient_specific = False
        brief.claim_context = "first_dose_reminder"
    elif signal.kind == SignalKind.timer and brief.claim_context == "cost":
        brief.moment = "cost"
        brief.patient_specific = False


def is_deferred(action: ProposedAction, now: datetime) -> bool:
    return action.send_at is not None and action.send_at > now + DEFER_GRACE


def _signal_channel(signal: Signal) -> Channel | None:
    value = signal.payload.get("channel")
    try:
        return Channel(str(value)) if value else Channel.sms
    except ValueError:
        return Channel.sms


def _question_for(signal: Signal) -> str:
    return {
        SignalKind.enrollment: "A new patient just enrolled. What should the first touch be?",
        SignalKind.reply: "The patient just replied. What should we address in the answer?",
        SignalKind.watch_event: "The patient watched part of a video. What should come next?",
        SignalKind.timer: "A follow-up timer fired. Should we reach out now, and with what?",
    }.get(signal.kind, "What, if anything, should happen next for this patient?")
