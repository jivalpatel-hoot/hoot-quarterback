"""A fully faked orchestrator for integration tests: no network, controllable clock."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from agents.base import Agent, AgentDeps, Recommendation
from quarterback.actions import ProposedAction
from quarterback.brief import Brief
from quarterback.config import Settings
from quarterback.content import ContentRepo
from quarterback.dispatch import DispatchResult
from quarterback.notifier import RecordingNotifier
from quarterback.orchestrator import Orchestrator, OrchestratorDeps
from quarterback.signals import Signal
from quarterback.twin import PatientTwin, ScoreName
from tests.fakes import ScriptedLLM
from tools.records import DecisionLogStore, EscalationStore
from tools.state_store import StateStore

RecFn = Callable[[PatientTwin, str, Signal | None], Recommendation]


class StubAgent(Agent):
    def __init__(
        self,
        deps: AgentDeps,
        name: str,
        fn: RecFn | None = None,
        dimension: ScoreName | None = None,
    ) -> None:
        super().__init__(deps)
        self.name = name
        self.dimension = dimension
        self.fn = fn
        self.questions: list[str] = []

    async def advise(self, twin, question, signal=None) -> Recommendation:
        self.questions.append(question)
        if self.fn:
            return self.fn(twin, question, signal)
        return Recommendation(agent=self.name)


class StubComposer:
    def __init__(self) -> None:
        self.briefs: list[Brief] = []
        self.feedback: list[str | None] = []
        self.body = "Hi Maya: Dr. Rivera here. Reply with any question and I will answer it."
        self.claims = ["LX-006"]

    async def compose(self, brief, twin, signal, feedback=None) -> ProposedAction:
        self.briefs.append(brief)
        self.feedback.append(feedback)
        return ProposedAction(
            patient_id=twin.patient_id,
            account_id=twin.account_id,
            purpose="reply" if signal.kind.value == "reply" else "journey",
            channel=brief.channel,
            body=self.body,
            claim_context=brief.claim_context,
            agent_provenance=[*brief.provenance, "stub_composer"],
            claims_used=self.claims,
        )


@dataclass
class FakeDispatcher:
    sent: list[ProposedAction] = field(default_factory=list)
    dry: list[ProposedAction] = field(default_factory=list)

    async def dispatch(self, action: ProposedAction, dry_run: bool) -> DispatchResult:
        assert "provenance_hook" in action.approved_by_hooks
        if dry_run:
            self.dry.append(action)
            return DispatchResult(status="dry_run")
        self.sent.append(action)
        return DispatchResult(status="sent", hoot_message_id=f"msg_{len(self.sent)}")


@dataclass
class Clock:
    now: datetime

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Harness:
    orchestrator: Orchestrator
    store: StateStore
    decisions: DecisionLogStore
    escalations: EscalationStore
    llm: ScriptedLLM
    composer: StubComposer
    dispatcher: FakeDispatcher
    notifier: RecordingNotifier
    agents: dict[str, StubAgent]
    clock: Clock


def build_harness(
    engine,
    settings: Settings,
    content: ContentRepo,
    llm: ScriptedLLM,
    start: datetime,
    agent_fns: dict[str, RecFn] | None = None,
    dry_run: bool = False,
    agents: dict[str, Agent] | None = None,
    composer=None,
    review=None,
) -> Harness:
    agent_fns = agent_fns or {}
    deps = AgentDeps(settings=settings, llm=llm, content=content)
    dims: dict[str, ScoreName] = {
        "clinical": "clinical_understanding",
        "emotional": "emotional_readiness",
        "behavioral": "behavioral_fit",
        "financial": "financial_confidence",
        "caregiver": "caregiver_alignment",
        "language": "language_fit",
    }
    names = [*dims, "consent", "escalation"]
    stub_agents = {n: StubAgent(deps, n, agent_fns.get(n), dims.get(n)) for n in names}
    store = StateStore(engine)
    decisions = DecisionLogStore(engine)
    escalations = EscalationStore(engine)
    composer = composer or StubComposer()
    dispatcher = FakeDispatcher()
    notifier = RecordingNotifier()
    clock = Clock(start)
    orch = Orchestrator(
        OrchestratorDeps(
            settings=settings,
            store=store,
            decisions=decisions,
            escalations=escalations,
            llm=llm,
            content=content,
            agents=agents or stub_agents,  # type: ignore[arg-type]
            composer=composer,
            dispatcher=dispatcher,
            notifier=notifier,
            review=review,
            clock=clock,
        ),
        dry_run=dry_run,
    )
    return Harness(
        orch, store, decisions, escalations, llm, composer, dispatcher, notifier, stub_agents, clock
    )
