"""Replays a sequence of fixture signals for one patient and asserts the moves."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agents.base import Move, Recommendation, Urgency
from hooks.claims import ClaimsCheck, StatementCheck
from hooks.hard_stop import HardStopClassification
from quarterback.signals import Signal, SignalKind, normalize_hoot_event
from quarterback.twin import Stage
from tests.orchestrator_harness import build_harness

FIXTURES = Path(__file__).parent / "fixtures" / "hoot_events"
T0 = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)  # 10:00 New York

CALM = HardStopClassification(
    clinical_question=0.02, distress=0.0, adverse_event=0.0, complaint=0.0, human_request=0.0
)


def fixture_signal(name: str, signal_id: str | None = None) -> Signal:
    event = json.loads((FIXTURES / f"{name}.json").read_text())
    if signal_id:
        event["id"] = signal_id
    return normalize_hoot_event(event)


def reply(text: str, signal_id: str) -> Signal:
    return Signal(
        signal_id=signal_id,
        patient_id="p_001",
        kind=SignalKind.reply,
        payload={"body": text, "channel": "sms", "message_id": signal_id},
    )


def claims_for(user: str) -> ClaimsCheck:
    if "Savings Card" in user and "$25" in user.split("PROPOSED PATIENT MESSAGE")[1]:
        return ClaimsCheck(
            statements=[StatementCheck(statement="$25", supported=True, claim_ids=["LX-007"])]
        )
    return ClaimsCheck(
        statements=[StatementCheck(statement="visits", supported=True, claim_ids=["LX-006"])]
    )


def financial(twin, question, signal) -> Recommendation:
    body = str((signal.payload if signal else {}).get("body", ""))
    if "much" in body:
        return Recommendation(
            agent="financial",
            address="Give the real monthly cost with the savings card.",
            urgency=Urgency.high,
            claim_context="cost",
            score=0.25,
            score_reason="asked about price",
        )
    return Recommendation(agent="financial")


@pytest.fixture
def harness(engine, settings, content, llm):
    llm.on(HardStopClassification, CALM)
    llm.on(ClaimsCheck, lambda system, user: claims_for(user))
    return build_harness(engine, settings, content, llm, T0, {"financial": financial})


async def test_journey_replay(harness) -> None:
    h = harness

    # 1. Enrollment: twin created, welcome sent.
    rec = await h.orchestrator.handle(fixture_signal("enrollment"))
    assert rec.move == Move.send
    assert rec.outcome == "sent"
    assert "clinical" in rec.agents_consulted and "caregiver" in rec.agents_consulted
    assert rec.agents_consulted[-2:] == ["consent", "escalation"]
    twin = h.store.get_twin("p_001")
    assert twin.decision_maker.value == "parent"
    assert twin.timer_reason == "follow_up"
    assert len(h.dispatcher.sent) == 1
    assert h.dispatcher.sent[0].claims_used == ["LX-006"]

    # 2. Partial watch: wait, with a timer.
    h.clock.now = T0 + timedelta(hours=3)
    rec = await h.orchestrator.handle(fixture_signal("watch_event"))
    assert rec.move == Move.wait
    assert set(rec.agents_consulted) >= {"emotional", "behavioral"}
    twin = h.store.get_twin("p_001")
    assert twin.history[-1].watch_pct == 40.0
    assert twin.timer_at is not None

    # 3. Cost question: financial consulted; cost answer sent with safety info appended.
    h.clock.now = T0 + timedelta(hours=4)
    h.composer.body = "Hi Maya: with the savings card many families pay $25 a month. Want details?"
    rec = await h.orchestrator.handle(fixture_signal("reply"))
    assert rec.move == Move.send
    assert "financial" in rec.agents_consulted
    assert rec.brief["claim_context"] == "cost"
    sent = h.dispatcher.sent[-1]
    assert sent.claims_used == ["LX-007"]
    assert sent.body.endswith("Restrictions apply. Not valid for government insurance.")
    twin = h.store.get_twin("p_001")
    assert twin.scores.financial_confidence.value == 0.25

    # 4. Adverse event reply: escalate before any specialist, send the safe holding message.
    h.clock.now = T0 + timedelta(hours=5)
    consulted_before = len(h.agents["clinical"].questions)
    rec = await h.orchestrator.handle(reply("she has a rash and her eyes hurt", "evt_reply_rash"))
    assert rec.move == Move.escalate
    assert len(h.agents["clinical"].questions) == consulted_before
    assert h.notifier.sent and "adverse_event" in h.notifier.sent[0].categories
    assert h.dispatcher.sent[-1].purpose == "holding"
    twin = h.store.get_twin("p_001")
    assert twin.stage == Stage.escalated
    assert twin.open_escalation is not None
    assert "rash" in twin.open_escalation.handoff_note
    assert [e.escalation_id for e in h.escalations.list()] == [twin.open_escalation.escalation_id]

    # 5. Timer while escalated: nothing goes out.
    h.clock.now = T0 + timedelta(days=2)
    sent_count = len(h.dispatcher.sent)
    rec = await h.orchestrator.handle(
        Signal(signal_id="timer:1", patient_id="p_001", kind=SignalKind.timer)
    )
    assert rec.move == Move.wait
    assert rec.outcome == "escalation_open"
    assert len(h.dispatcher.sent) == sent_count

    # 6. Opt out: act, consent recorded, journey paused.
    rec = await h.orchestrator.handle(fixture_signal("opt_out"))
    assert rec.move == Move.act or rec.outcome == "escalation_open"
    twin = h.store.get_twin("p_001")
    assert twin.consent.opted_out_at is not None
    assert not twin.consent.sms_opted_in

    log = h.decisions.for_patient("p_001")
    assert [r.move for r in log] == ["send", "wait", "send", "escalate", "wait", rec.move]
    assert all(r.signal_id for r in log)
    assert log[0].hook_results[-1]["hook"] == "provenance_hook"


async def test_opt_out_is_act(harness) -> None:
    await harness.orchestrator.handle(fixture_signal("enrollment"))
    rec = await harness.orchestrator.handle(fixture_signal("opt_out"))
    assert rec.move == Move.act
    twin = harness.store.get_twin("p_001")
    assert twin.stage == Stage.paused
    assert twin.timer_at is None


async def test_duplicate_signal_ignored(harness) -> None:
    await harness.orchestrator.handle(fixture_signal("enrollment"))
    assert await harness.orchestrator.handle(fixture_signal("enrollment")) is None
    assert len(harness.dispatcher.sent) == 1


async def test_unknown_patient_dropped(harness) -> None:
    assert await harness.orchestrator.handle(fixture_signal("reply")) is None


async def test_dry_run_never_calls_hoot(engine, settings, content, llm) -> None:
    llm.on(HardStopClassification, CALM).on(ClaimsCheck, lambda s, u: claims_for(u))
    h = build_harness(engine, settings, content, llm, T0, dry_run=True)
    rec = await h.orchestrator.handle(fixture_signal("enrollment"))
    assert rec.outcome == "dry_run"
    assert rec.dry_run is True
    assert h.dispatcher.sent == []
    assert len(h.dispatcher.dry) == 1


async def test_quiet_hours_defers_then_sends_on_timer(engine, settings, content, llm) -> None:
    llm.on(HardStopClassification, CALM).on(ClaimsCheck, lambda s, u: claims_for(u))
    night = datetime(2026, 12, 2, 3, 30, tzinfo=UTC)  # 22:30 New York
    h = build_harness(engine, settings, content, llm, night)
    rec = await h.orchestrator.handle(fixture_signal("enrollment"))
    assert rec.outcome == "deferred"
    assert h.dispatcher.sent == []
    twin = h.store.get_twin("p_001")
    assert twin.pending_action is not None
    assert twin.timer_at == datetime(2026, 12, 2, 13, 0, tzinfo=UTC)
    assert not any(t.direction.value == "outbound" for t in twin.history)

    h.clock.now = datetime(2026, 12, 2, 13, 0, 30, tzinfo=UTC)
    rec = await h.orchestrator.handle(
        Signal(signal_id="timer:p", patient_id="p_001", kind=SignalKind.timer)
    )
    assert rec.outcome == "sent"
    assert len(h.dispatcher.sent) == 1
    twin = h.store.get_twin("p_001")
    assert twin.pending_action is None
    assert sum(t.direction.value == "outbound" for t in twin.history) == 1


async def test_claims_block_gets_one_revision(engine, settings, content, llm) -> None:
    attempts = {"n": 0}

    def flaky_claims(system, user):
        attempts["n"] += 1
        supported = attempts["n"] > 1
        return ClaimsCheck(
            statements=[
                StatementCheck(
                    statement="cures it",
                    supported=supported,
                    claim_ids=["LX-001"] if supported else [],
                )
            ]
        )

    llm.on(HardStopClassification, CALM).on(ClaimsCheck, flaky_claims)
    h = build_harness(engine, settings, content, llm, T0)
    rec = await h.orchestrator.handle(fixture_signal("enrollment"))
    assert rec.outcome == "sent"
    assert h.composer.feedback == [None, "unsupported statements: cures it"]


async def test_emotional_pause_overrides_send(engine, settings, content, llm) -> None:
    llm.on(HardStopClassification, CALM).on(ClaimsCheck, lambda s, u: claims_for(u))

    def emotional(twin, q, s):
        return Recommendation(
            agent="emotional", suggested_move=Move.wait, wait_hours=24, address="give space"
        )

    h = build_harness(engine, settings, content, llm, T0, {"emotional": emotional})
    await h.orchestrator.handle(fixture_signal("enrollment"))
    h.clock.now = T0 + timedelta(hours=1)
    rec = await h.orchestrator.handle(reply("I'm just so worried about all this", "evt_worried"))
    assert "emotional" in rec.agents_consulted
    assert rec.move == Move.wait
    twin = h.store.get_twin("p_001")
    assert twin.timer_at == T0 + timedelta(hours=25)


async def test_real_agents_with_model_down_still_decide(engine, settings, content, llm) -> None:
    """With every specialist model call failing, baselines still produce a sane decision."""
    from agents.base import AgentAdvice, AgentDeps
    from agents.registry import build_default_agents
    from tools.llm import LLMError

    llm.on(HardStopClassification, CALM).on(ClaimsCheck, lambda s, u: claims_for(u))
    llm.on(AgentAdvice, LLMError("down"))
    agents = build_default_agents(AgentDeps(settings=settings, llm=llm, content=content))
    h = build_harness(engine, settings, content, llm, T0, agents=agents)
    await h.orchestrator.handle(fixture_signal("enrollment"))
    h.clock.now = T0 + timedelta(hours=2)
    h.composer.body = "Hi Maya: with the savings card many families pay $25 a month. Want details?"
    rec = await h.orchestrator.handle(fixture_signal("reply"))
    assert rec.move == Move.send
    assert "financial" in rec.agents_consulted
    assert rec.brief["claim_context"] == "cost"
    twin = h.store.get_twin("p_001")
    assert twin.scores.financial_confidence.value < 0.5
