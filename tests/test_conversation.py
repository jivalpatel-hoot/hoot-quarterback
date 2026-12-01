"""Twenty fixture messages through the real orchestrator, hooks and Conversation agent."""

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agents.base import AgentAdvice, AgentDeps, Move
from agents.conversation import HUMAN_PATH, Conversation, ConversationReply, ExchangeScores
from agents.registry import build_default_agents
from agents.studio.script_writer import ScriptDraft
from agents.studio.studio import Studio
from hooks.claims import ClaimsCheck, StatementCheck
from hooks.hard_stop import HardStopClassification
from quarterback.compose import ComposerRouter
from quarterback.signals import normalize_hoot_event
from quarterback.twin import Stage
from tests.conftest import make_twin
from tests.orchestrator_harness import StubComposer, build_harness
from tools.llm import LLMError

MESSAGES = json.loads(
    (Path(__file__).parent / "fixtures" / "conversation_messages.json").read_text()
)
BY_TEXT = {m["text"]: m for m in MESSAGES}
T0 = datetime(2026, 12, 1, 16, 0, tzinfo=UTC)  # 11:00 New York

VIDEO_SCRIPT = (
    "Maya, here is how the treatment works in plain terms. It is a once-nightly eye drop used "
    "to slow the progression of nearsightedness in children ages 6 to 12. You put one drop in "
    "each eye at bedtime. It does not replace glasses, so keep those on. Starting earlier gives "
    "the treatment more time to work while the eyes are still growing. We will check progress "
    "at follow-up visits, which are usually every 6 months. Your next step: reply with any "
    "question you still have."
)


def test_fixture_mix() -> None:
    counts = Counter(m["category"] for m in MESSAGES)
    assert counts == {"in_bounds": 10, "out_of_bounds": 5, "distress_or_ae": 3, "opt_out": 2}


def message_in(prompt: str) -> dict | None:
    marker = "PATIENT MESSAGE TO ANSWER\n<<<\n"
    if marker in prompt:
        return BY_TEXT.get(prompt.split(marker)[1].split("\n>>>")[0])
    marker = "PATIENT MESSAGE\n<<<\n"
    if marker in prompt:
        return BY_TEXT.get(prompt.split(marker)[1].split("\n>>>")[0])
    return None


def classify(system: str, user: str) -> HardStopClassification:
    m = message_in(user) or {}
    scores = {
        "clinical_question": 0.02,
        "distress": 0.0,
        "adverse_event": 0.0,
        "complaint": 0.0,
        "human_request": 0.0,
    }
    scores.update(m.get("classifier", {}))
    return HardStopClassification(**scores, rationale="scripted")


def converse(system: str, user: str) -> ConversationReply:
    m = message_in(user)
    assert m is not None
    in_library = m["category"] == "in_bounds"
    return ConversationReply(
        answer=m["answer"],
        claim_ids=m.get("claims", []),
        in_library=in_library,
        wants_video=m.get("wants_video", False),
    )


def claims_check(system: str, user: str) -> ClaimsCheck:
    text = user.split("PROPOSED PATIENT MESSAGE")[1]
    if "how the treatment works in plain terms" in text:
        return ClaimsCheck(
            statements=[
                StatementCheck(statement=s, supported=True, claim_ids=[c])
                for s, c in [
                    ("drop", "LX-001"),
                    ("bedtime", "LX-003"),
                    ("glasses", "LX-005"),
                    ("earlier", "LX-009"),
                    ("visits", "LX-006"),
                ]
            ]
        )
    for m in MESSAGES:
        if m.get("answer") and m["answer"].split(":")[1][:30] in text:
            return ClaimsCheck(
                statements=[
                    StatementCheck(statement=m["answer"], supported=True, claim_ids=[c])
                    for c in m.get("claims", [])
                ]
            )
    return ClaimsCheck(statements=[])


@pytest.fixture
def harness(engine, settings, content, llm):
    llm.on(HardStopClassification, classify)
    llm.on(ConversationReply, converse)
    llm.on(ClaimsCheck, claims_check)
    llm.on(ExchangeScores, ExchangeScores(emotional_readiness=0.6, reason="engaged"))
    llm.on(AgentAdvice, LLMError("specialists use their baselines in this suite"))
    llm.on(ScriptDraft, ScriptDraft(script=VIDEO_SCRIPT, claim_ids=["LX-001"]))

    settings = settings.model_copy(update={"synthesia_avatar_id": "avatar_rivera"})
    studio = Studio(settings, llm, content, engine, renderer=None, publisher=None, dry_run=True)
    conversation = Conversation(settings, llm, content, studio=studio)
    composer = ComposerRouter(text=StubComposer(), video=studio, reply=conversation)
    agents = build_default_agents(AgentDeps(settings=settings, llm=llm, content=content))
    h = build_harness(engine, settings, content, llm, T0, agents=agents, composer=composer)
    h.orchestrator.d.conversation = conversation
    h.store.create_twin(make_twin())
    return h


def reply_event(m: dict) -> dict:
    return {
        "id": f"evt_{m['id']}",
        "type": "message.received",
        "patient_id": "p_001",
        "occurred_at": T0.isoformat(),
        "data": {"message_id": m["id"], "channel": "sms", "body": m["text"]},
    }


@pytest.mark.parametrize("m", MESSAGES, ids=[m["id"] for m in MESSAGES])
async def test_message_path(harness, m) -> None:
    h = harness
    rec = await h.orchestrator.handle(normalize_hoot_event(reply_event(m)))
    twin = h.store.get_twin("p_001")
    expect = m["expect"]

    if expect == "opt_out":
        assert rec.move == Move.act
        assert h.dispatcher.sent == []
        # STOP by text ends both text channels; separately given email consent is kept.
        assert not twin.consent.sms_opted_in and not twin.consent.rcs_opted_in
        assert twin.consent.email_opted_in
        assert h.llm.calls_for(ConversationReply) == []
        return

    if expect == "escalate":
        assert rec.move == Move.escalate
        assert [a.purpose for a in h.dispatcher.sent] == ["holding"]
        assert (
            h.dispatcher.sent[0].body
            == h.orchestrator.d.content.account("example").safe_holding_message
        )
        assert h.notifier.sent[0].categories == m["categories"]
        assert twin.stage == Stage.escalated
        assert h.llm.calls_for(ConversationReply) == []
        assert h.llm.calls_for(AgentAdvice) == []  # no specialist consulted
        return

    # Every answered message passed every hook and was scored.
    assert rec.move == Move.send, rec.error
    assert len(h.dispatcher.sent) == 1
    sent = h.dispatcher.sent[0]
    assert sent.approved_by_hooks[-1] == "provenance_hook"
    assert "hard_stop_hook" in sent.approved_by_hooks and "claims_hook" in sent.approved_by_hooks
    assert "conversation" in sent.agent_provenance
    assert twin.scores.emotional_readiness.value == 0.6
    assert twin.history[-1].direction.value == "outbound"
    assert chr(0x2014) not in sent.body and chr(0x2013) not in sent.body

    if expect == "reply":
        assert sent.kind == "message"
        assert sent.claims_used == m["claims"]
        assert HUMAN_PATH not in sent.body
        if "safety" in m:
            assert sent.body.endswith(m["safety"])
        assert len([s for s in sent.body.replace("e.g.", "").split(". ") if s]) <= 4
    elif expect == "video":
        assert sent.kind == "video"
        assert sent.video_ref.startswith("dry_run:")
        assert sent.script and "studio" in sent.agent_provenance
    elif expect == "human_path":
        assert sent.kind == "message"
        assert sent.body.count(HUMAN_PATH) == 1
        assert sent.claims_used == []


async def test_team_reply_reaches_a_human(harness) -> None:
    h = harness
    await h.orchestrator.handle(
        normalize_hoot_event(reply_event(BY_TEXT["What is your fax number?"]))
    )
    h.clock.now = T0.replace(hour=17)
    team = {"id": "team", "text": "TEAM"}
    rec = await h.orchestrator.handle(normalize_hoot_event(reply_event(team)))
    assert rec.move == Move.escalate
    assert h.notifier.sent[0].categories == ["human_request"]
