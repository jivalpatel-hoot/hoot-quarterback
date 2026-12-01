from datetime import UTC, datetime, timedelta

import pytest

from agents.base import AgentAdvice, AgentDeps, Move, Recommendation, Urgency
from agents.behavioral import BehavioralAgent
from agents.caregiver import CaregiverAgent
from agents.clinical import ClinicalAgent
from agents.consent import ConsentAgent
from agents.emotional import EmotionalAgent
from agents.escalation import EscalationAgent, HandoffNote
from agents.financial import FinancialAgent
from agents.language import LanguageAgent
from agents.learning import LearningRecorder
from agents.registry import build_default_agents
from quarterback.twin import (
    Channel,
    DecisionMaker,
    Direction,
    Stage,
    TouchKind,
    TouchRecord,
)
from tests.conftest import make_twin
from tools.llm import LLMError
from tools.records import DecisionRecord

NOW = datetime(2026, 12, 1, 15, tzinfo=UTC)


@pytest.fixture
def deps(settings, llm, content) -> AgentDeps:
    return AgentDeps(settings=settings, llm=llm, content=content)


def with_reply(text: str, **kw):
    twin = make_twin(**kw)
    twin.history = [
        TouchRecord(
            timestamp=NOW - timedelta(hours=30),
            direction=Direction.outbound,
            channel=Channel.sms,
            kind=TouchKind.text,
        ),
        TouchRecord(
            timestamp=NOW - timedelta(minutes=5),
            direction=Direction.inbound,
            channel=Channel.sms,
            kind=TouchKind.question if "?" in text else TouchKind.reply,
            text=text,
        ),
    ]
    return twin


def assert_shape(rec: Recommendation, agent: str) -> None:
    assert isinstance(rec, Recommendation)
    assert rec.agent == agent
    assert isinstance(rec.address, str)
    assert rec.urgency in set(Urgency)
    assert 0 <= rec.confidence <= 1
    assert isinstance(rec.flags, list)


# clinical -------------------------------------------------------------------------------------


async def test_clinical_drafts_brief_from_library(deps, llm) -> None:
    llm.on(AgentAdvice, LLMError("down"))
    rec = await ClinicalAgent(deps).advise(make_twin(), "first touch?")
    assert_shape(rec, "clinical")
    assert rec.clinical_brief and "slow the progression" in rec.clinical_brief
    assert rec.claim_context == "education"


async def test_clinical_flags_clinician_even_if_model_does_not(deps, llm) -> None:
    llm.on(AgentAdvice, AgentAdvice(address="explain drops", flags=[], confidence=0.9))
    twin = with_reply("Should we skip a dose if she has a cold?")
    rec = await ClinicalAgent(deps).advise(twin, "reply")
    assert "needs_clinician" in rec.flags
    assert rec.urgency == Urgency.high
    assert rec.address == "explain drops"
    assert "APPROVED CLAIM LIBRARY" in llm.calls[0].user
    assert llm.calls[0].system.startswith("You are the Clinical specialist")


# emotional ------------------------------------------------------------------------------------


async def test_emotional_slows_down_anxious_parent(deps, llm) -> None:
    llm.on(AgentAdvice, LLMError("down"))
    rec = await EmotionalAgent(deps).advise(with_reply("I'm really worried about this"), "reply")
    assert_shape(rec, "emotional")
    assert rec.suggested_move == Move.wait
    assert rec.wait_hours == 24
    assert "reassuring" in rec.tone
    assert rec.score is not None and rec.score < 0.5


async def test_emotional_never_forces_send(deps, llm) -> None:
    llm.on(AgentAdvice, AgentAdvice(address="go", suggested_move="send"))
    rec = await EmotionalAgent(deps).advise(make_twin(), "timer")
    assert rec.suggested_move is None


# behavioral -----------------------------------------------------------------------------------


async def test_behavioral_prefers_video_for_watchers_and_sizes_ask(deps, llm) -> None:
    llm.on(AgentAdvice, AgentAdvice(address="hook", framing="gain, story"))
    twin = make_twin(decision_maker=DecisionMaker.parent)
    twin.history = [
        TouchRecord(direction=Direction.outbound, kind=TouchKind.text),
        TouchRecord(direction=Direction.outbound, kind=TouchKind.text),
        TouchRecord(direction=Direction.inbound, kind=TouchKind.watch_event, watch_pct=90),
    ]
    rec = await BehavioralAgent(deps).advise(twin, "timer")
    assert_shape(rec, "behavioral")
    assert rec.video_suggested is True
    assert any(c.startswith("ask:") for c in rec.script_constraints)
    assert "story" in rec.framing


# financial ------------------------------------------------------------------------------------


async def test_financial_high_urgency_on_price_even_if_model_says_low(deps, llm) -> None:
    llm.on(AgentAdvice, AgentAdvice(address="mention the card", urgency=Urgency.low))
    rec = await FinancialAgent(deps).advise(with_reply("how much is this?"), "reply")
    assert_shape(rec, "financial")
    assert rec.urgency == Urgency.high
    assert rec.claim_context == "cost"
    assert "cost_objection" in rec.flags
    assert "Lumivex Savings Card" in llm.calls[0].user


async def test_financial_quiet_without_cost(deps, llm) -> None:
    llm.on(AgentAdvice, LLMError("down"))
    rec = await FinancialAgent(deps).advise(with_reply("what time is the visit?"), "reply")
    assert rec.urgency == Urgency.low


# caregiver ------------------------------------------------------------------------------------


async def test_caregiver_spots_second_decider(deps, llm) -> None:
    llm.on(AgentAdvice, LLMError("down"))
    twin = with_reply("I need to ask my husband first", decision_maker=DecisionMaker.parent)
    rec = await CaregiverAgent(deps).advise(twin, "reply")
    assert_shape(rec, "caregiver")
    assert rec.audience == DecisionMaker.parent
    assert "second_thread_needed" in rec.flags


# language -------------------------------------------------------------------------------------


async def test_language_detects_mismatch(deps, llm) -> None:
    llm.on(AgentAdvice, AgentAdvice(address="use English", script_constraints=["Write in English"]))
    rec = await LanguageAgent(deps).advise(with_reply("Hola, cuanto cuesta?"), "reply")
    assert_shape(rec, "language")
    assert "language_mismatch" in rec.flags
    assert rec.script_constraints[0] == "Write in Spanish"


# consent --------------------------------------------------------------------------------------


async def test_consent_vetoes_opt_out_and_recommends_channel(deps, llm) -> None:
    agent = ConsentAgent(deps)
    twin = make_twin()
    twin.consent.opted_out_at = NOW
    rec = await agent.advise(twin, "q")
    assert_shape(rec, "consent")
    assert rec.veto

    twin = make_twin(channel_preference=Channel.sms)
    twin.consent.sms_opted_in = twin.consent.rcs_opted_in = False
    rec = await agent.advise(twin, "q")
    assert not rec.veto
    assert rec.channel == Channel.email
    assert llm.calls == []


# escalation -----------------------------------------------------------------------------------


async def test_escalation_routes_and_writes_handoff(deps, llm) -> None:
    llm.on(HandoffNote, HandoffNote(note="Parent asked about skipping doses. Call back today."))
    agent = EscalationAgent(deps)
    rec = await agent.advise(
        with_reply("can we skip?"),
        "reply. Flags from other agents: needs_clinician, cost_objection.",
    )
    assert_shape(rec, "escalation")
    assert rec.suggested_move == Move.escalate
    assert rec.assignee_role == "nurse_line"
    assert rec.handoff_note.startswith("Parent asked")


async def test_escalation_no_flags_no_human(deps, llm) -> None:
    rec = await EscalationAgent(deps).advise(make_twin(), "q Flags from other agents: none.")
    assert rec.suggested_move is None
    assert llm.calls == []


async def test_escalation_template_when_model_down(deps, llm) -> None:
    llm.on(HandoffNote, LLMError("down"))
    rec = await EscalationAgent(deps).advise(
        with_reply("I want to talk to a person"), "q Flags from other agents: needs_human."
    )
    assert "I want to talk to a person" in rec.handoff_note


# learning and registry ------------------------------------------------------------------------


def test_learning_records_decisions_and_outcomes(engine) -> None:
    recorder = LearningRecorder(engine)
    twin = make_twin(stage=Stage.deciding)

    def record(i: int, kind: str) -> DecisionRecord:
        return DecisionRecord(
            decision_id=f"d{i}",
            patient_id="p_001",
            account_id="example",
            signal_id=f"s{i}",
            signal_kind=kind,
            created_at=NOW + timedelta(minutes=i),
            move="send",
            outcome="sent",
            brief={"framing": "gain, story"},
        )

    recorder._write(record(1, "enrollment"), twin)
    recorder._write(record(2, "reply"), twin)
    rows = recorder.records("p_001")
    assert [r["kind"] for r in rows] == ["decision", "outcome", "decision"]
    assert rows[1]["follows_decision_id"] == "d1"
    assert rows[0]["framing"] == "gain, story"


def test_registry_builds_all_advisers(deps) -> None:
    agents = build_default_agents(deps)
    assert set(agents) == {
        "clinical",
        "emotional",
        "behavioral",
        "financial",
        "caregiver",
        "language",
        "consent",
        "escalation",
    }
    for name, agent in agents.items():
        if name not in ("consent", "escalation"):
            assert agent.prompt(), f"{name} has no prompt file"
