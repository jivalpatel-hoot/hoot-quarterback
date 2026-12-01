"""Build the production runtime from settings. Tests assemble their own with fakes."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine

from agents.base import Agent, AgentDeps
from agents.conversation import Conversation
from agents.learning import LearningRecorder
from agents.message_writer import MessageWriter
from agents.studio.publisher import Publisher
from agents.studio.renderer import Renderer
from agents.studio.studio import Studio
from audit.review import AccountSettingsStore, ReviewGate, ReviewService, ReviewStore
from audit.services import AuditServices
from quarterback.compose import ComposerRouter
from quarterback.config import Settings
from quarterback.content import ContentRepo
from quarterback.dispatch import HootDispatcher
from quarterback.notifier import LoggingNotifier
from quarterback.orchestrator import Orchestrator, OrchestratorDeps
from quarterback.session import (
    AgentSdkPredictor,
    FallbackPredictor,
    HeuristicPredictor,
    Predictor,
)
from tools.db import make_engine
from tools.hoot_client import HootClient
from tools.llm import LLM, AnthropicLLM
from tools.records import DecisionLogStore, EscalationStore
from tools.state_store import StateStore
from tools.synthesia_client import SynthesiaClient


def build_agents(deps: AgentDeps) -> dict[str, Agent]:
    from agents.registry import build_default_agents

    return build_default_agents(deps)


def build_studio(
    settings: Settings,
    llm: LLM,
    content: ContentRepo,
    engine: Engine,
    hoot: HootClient,
    *,
    dry_run: bool,
) -> Studio:
    synthesia = SynthesiaClient(settings.synthesia_api_key, settings.synthesia_api_base)
    return Studio(
        settings,
        llm,
        content,
        engine,
        Renderer(synthesia, engine),
        Publisher(hoot),
        dry_run=dry_run,
    )


def build_predictor(settings: Settings) -> Predictor:
    if settings.predictor == "heuristic":
        return HeuristicPredictor()
    return FallbackPredictor(AgentSdkPredictor(settings, settings.agent_sessions_dir))


@dataclass
class Runtime:
    settings: Settings
    engine: Engine
    store: StateStore
    decisions: DecisionLogStore
    escalations: EscalationStore
    hoot: HootClient
    content: ContentRepo
    llm: LLM
    studio: Studio
    audit: AuditServices
    orchestrator: Orchestrator


def build_runtime(settings: Settings, dry_run: bool | None = None) -> Runtime:
    engine = make_engine(settings.database_url)
    store = StateStore(engine)
    decisions = DecisionLogStore(engine)
    escalations = EscalationStore(engine)
    content = ContentRepo(settings.content_dir)
    llm = AnthropicLLM(
        settings.model,
        settings.anthropic_api_key or None,
        refusal_fallbacks=settings.refusal_fallbacks,
    )
    hoot = HootClient(settings.hoot_api_base, settings.hoot_api_key)
    agent_deps = AgentDeps(settings=settings, llm=llm, content=content)
    effective_dry_run = settings.dry_run if dry_run is None else dry_run
    studio = build_studio(settings, llm, content, engine, hoot, dry_run=effective_dry_run)
    conversation = Conversation(settings, llm, content, studio=studio)
    composer = ComposerRouter(
        text=MessageWriter(settings, llm, content), video=studio, reply=conversation
    )
    account_settings = AccountSettingsStore(engine, content)
    review_queue = ReviewStore(engine)
    dispatcher = HootDispatcher(hoot)
    deps = OrchestratorDeps(
        settings=settings,
        store=store,
        decisions=decisions,
        escalations=escalations,
        llm=llm,
        content=content,
        agents=build_agents(agent_deps),
        composer=composer,
        dispatcher=dispatcher,
        review=ReviewGate(account_settings, review_queue),
        notifier=LoggingNotifier(),
        predictor=build_predictor(settings),
        observers=[LearningRecorder(engine)],
        conversation=conversation,
    )
    audit = AuditServices(
        store=store,
        decisions=decisions,
        escalations=escalations,
        review_queue=review_queue,
        account_settings=account_settings,
        review=ReviewService(
            settings=settings,
            store=store,
            queue=review_queue,
            escalations=escalations,
            decisions=decisions,
            content=content,
            llm=llm,
            dispatcher=dispatcher,
            dry_run=effective_dry_run,
        ),
    )
    return Runtime(
        settings=settings,
        engine=engine,
        store=store,
        decisions=decisions,
        escalations=escalations,
        hoot=hoot,
        content=content,
        llm=llm,
        studio=studio,
        audit=audit,
        orchestrator=Orchestrator(deps, dry_run=dry_run),
    )
