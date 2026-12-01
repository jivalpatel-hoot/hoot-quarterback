from datetime import UTC, datetime, timedelta

from agents.base import Move, Recommendation, Urgency
from agents.registry import select_agents
from quarterback.resolver import resolve
from quarterback.signals import Signal, SignalKind
from quarterback.twin import Channel, DecisionMaker, Direction, TouchKind, TouchRecord
from tests.conftest import make_twin

NOW = datetime(2026, 12, 1, 15, tzinfo=UTC)


def r(agent: str, **kw) -> Recommendation:
    return Recommendation(agent=agent, **kw)


# Resolver: the CLAUDE.md precedence rule --------------------------------------------------------


def test_consent_veto_beats_everything() -> None:
    recs = [
        r("financial", address="cost", urgency=Urgency.high),
        r("consent", veto=True, veto_reason="no channel", wait_hours=72),
    ]
    brief = resolve(recs, make_twin(), Move.send)
    assert brief.move == Move.wait
    assert brief.vetoed_by == ["consent"]
    assert brief.wait_hours == 72


def test_escalation_agent_escalates() -> None:
    recs = [
        r("clinical", flags=["needs_clinician"]),
        r("escalation", suggested_move=Move.escalate, address="clinical question"),
    ]
    brief = resolve(recs, make_twin(), Move.send)
    assert brief.move == Move.escalate
    assert brief.escalate_reason == "clinical question"


def test_clinical_wins_ties_and_is_always_carried() -> None:
    recs = [
        r("clinical", address="explain nightly drops", clinical_brief="one drop each eye"),
        r("financial", address="mention savings card"),
    ]
    brief = resolve(recs, make_twin(), Move.send)
    assert brief.what_to_say.startswith("explain nightly drops")
    assert brief.clinical_brief == "one drop each eye"


def test_urgent_financial_topic_keeps_clinical_accuracy() -> None:
    recs = [
        r("clinical", address="dosing is nightly"),
        r("financial", address="cost answer", urgency=Urgency.high, claim_context="cost"),
    ]
    brief = resolve(recs, make_twin(), Move.send)
    assert brief.what_to_say.startswith("cost answer")
    assert "dosing is nightly" in brief.what_to_say
    assert brief.claim_context == "cost"


def test_emotional_slows_and_overrides_behavioral_tone() -> None:
    recs = [
        r("behavioral", tone="upbeat", framing="loss", video_suggested=True),
        r("emotional", tone="gentle", suggested_move=Move.wait, wait_hours=12),
    ]
    brief = resolve(recs, make_twin(), Move.send)
    assert brief.move == Move.wait
    assert brief.tone == "gentle"
    assert brief.framing == "loss"
    assert brief.wait_hours == 12


def test_emotional_cannot_force_a_send() -> None:
    brief = resolve([r("emotional", suggested_move=Move.send)], make_twin(), Move.wait)
    assert brief.move == Move.wait


def test_fill_ins_channel_audience_constraints() -> None:
    recs = [
        r("consent", channel=Channel.rcs),
        r("caregiver", audience=DecisionMaker.parent),
        r("language", script_constraints=["Spanish", "grade 5"], video_suggested=True),
    ]
    brief = resolve(recs, make_twin(), Move.send)
    assert brief.channel == Channel.rcs
    assert brief.audience == DecisionMaker.parent
    assert brief.script_constraints == ["Spanish", "grade 5"]
    assert brief.video_needed


# Registry: who gets consulted ------------------------------------------------------------------


def sig(kind: SignalKind, **payload) -> Signal:
    return Signal(signal_id="s", patient_id="p_001", kind=kind, payload=payload)


def test_cost_reply_consults_financial() -> None:
    agents = select_agents(make_twin(), sig(SignalKind.reply, body="How much is this?"), NOW)
    assert "financial" in agents and "clinical" in agents
    assert agents[-2:] == ["consent", "escalation"]


def test_spanish_and_caregiver_reply() -> None:
    agents = select_agents(
        make_twin(), sig(SignalKind.reply, body="Hola, mi hijo needs to ask my husband"), NOW
    )
    assert {"language", "caregiver"} <= set(agents)


def test_score_delta_selects_dimension_agent() -> None:
    twin = make_twin()
    twin.scores_at_last_wake = twin.scores.values()
    twin.scores.set("caregiver_alignment", 0.2, "partner disagrees")
    agents = select_agents(twin, sig(SignalKind.delivery_status), NOW)
    assert agents == ["consent", "escalation"]  # delivery status never consults specialists
    agents = select_agents(twin, sig(SignalKind.timer), NOW)
    assert "caregiver" in agents


def test_silence_consults_emotional_and_behavioral() -> None:
    twin = make_twin(
        history=[
            TouchRecord(
                timestamp=NOW - timedelta(days=4), direction=Direction.inbound, kind=TouchKind.reply
            )
        ]
    )
    assert {"emotional", "behavioral"} <= set(select_agents(twin, sig(SignalKind.timer), NOW))


def test_opt_out_consults_only_always_on() -> None:
    assert select_agents(make_twin(), sig(SignalKind.opt_out), NOW) == ["consent", "escalation"]
