"""Build the production runtime from settings. Tests assemble their own with fakes."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine

from agents.base import Agent, AgentDeps
from agents.message_writer import MessageWriter
from quarterback.compose import ComposerRouter
from quarterback.config import Settings
from quarterback.content import ContentRepo
from quarterback.dispatch import HootDispatcher
from quarterback.notifier import LoggingNotifier
from quarterback.orchestrator import Orchestrator, OrchestratorDeps
from quarterback.session import AgentSdkPredictor, FallbackPredictor
from tools.db import make_engine
from tools.hoot_client import HootClient
from tools.llm import AnthropicLLM
from tools.records import DecisionLogStore, EscalationStore
from tools.state_store import StateStore


def build_agents(deps: AgentDeps) -> dict[str, Agent]:
    """Specialist agents by name. Filled in by agents.registry once the agents exist."""
    try:
        from agents.registry import build_default_agents
    except ImportError:
        return {}
    return build_default_agents(deps)


@dataclass
class Runtime:
    settings: Settings
    engine: Engine
    store: StateStore
    decisions: DecisionLogStore
    escalations: EscalationStore
    hoot: HootClient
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
    composer = ComposerRouter(text=MessageWriter(settings, llm, content))
    deps = OrchestratorDeps(
        settings=settings,
        store=store,
        decisions=decisions,
        escalations=escalations,
        llm=llm,
        content=content,
        agents=build_agents(agent_deps),
        composer=composer,
        dispatcher=HootDispatcher(hoot),
        notifier=LoggingNotifier(),
        predictor=FallbackPredictor(AgentSdkPredictor(settings, settings.agent_sessions_dir)),
    )
    return Runtime(
        settings=settings,
        engine=engine,
        store=store,
        decisions=decisions,
        escalations=escalations,
        hoot=hoot,
        orchestrator=Orchestrator(deps, dry_run=dry_run),
    )
