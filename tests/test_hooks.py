from datetime import UTC, datetime, timedelta

import pytest

from hooks.base import Allow, Block, Modify
from hooks.claims import ClaimsCheck, StatementCheck, claims_hook
from hooks.consent import consent_hook, in_quiet_hours, next_allowed_time
from hooks.hard_stop import HardStopClassification, hard_stop_hook
from hooks.phi_channel import phi_channel_hook
from hooks.pipeline import run_hooks
from hooks.provenance import provenance_hook
from hooks.send_cap import send_cap_hook
from hooks.style import dash_hook
from quarterback.actions import ProposedAction
from quarterback.twin import (
    Channel,
    Direction,
    Escalation,
    TouchKind,
    TouchRecord,
)
from tests.conftest import make_ctx, make_twin
from tools.llm import LLMError

# 2026-12-01 18:00 UTC is 13:00 in New York: outside quiet hours.
DAY = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
# 2026-12-02 03:30 UTC is 22:30 in New York: inside quiet hours (21 to 8).
NIGHT = datetime(2026, 12, 2, 3, 30, tzinfo=UTC)

CALM = HardStopClassification(
    clinical_question=0.05, distress=0.0, adverse_event=0.0, complaint=0.0, human_request=0.0
)


def action(**kw) -> ProposedAction:
    base = {
        "patient_id": "p_001",
        "account_id": "example",
        "channel": Channel.sms,
        "body": "Hi Maya: your next visit is a good time to ask questions.",
        "claim_context": "education",
    }
    base.update(kw)
    return ProposedAction(**base)


def inbound(text: str, at: datetime) -> TouchRecord:
    return TouchRecord(
        timestamp=at,
        direction=Direction.inbound,
        channel=Channel.sms,
        kind=TouchKind.reply,
        text=text,
    )


def outbound(at: datetime) -> TouchRecord:
    return TouchRecord(
        timestamp=at, direction=Direction.outbound, channel=Channel.sms, kind=TouchKind.text
    )


@pytest.fixture
def ctx(settings, llm, content):
    return make_ctx(settings, llm, content, DAY)


# consent_hook ---------------------------------------------------------------------------------


async def test_consent_blocks_opted_out(ctx) -> None:
    twin = make_twin()
    twin.consent.opted_out_at = DAY
    result = await consent_hook(twin, action(), ctx)
    assert isinstance(result, Block)
    assert "opted out" in result.reason


async def test_consent_blocks_channel_not_opted_in(ctx) -> None:
    twin = make_twin()
    twin.consent.email_opted_in = False
    assert isinstance(await consent_hook(twin, action(channel=Channel.email), ctx), Block)


async def test_consent_allows_daytime(ctx) -> None:
    assert isinstance(await consent_hook(make_twin(), action(), ctx), Allow)


async def test_consent_modifies_quiet_hours_to_next_morning(settings, llm, content) -> None:
    ctx = make_ctx(settings, llm, content, NIGHT)
    result = await consent_hook(make_twin(), action(), ctx)
    assert isinstance(result, Modify)
    # 08:00 New York on 2026-12-02 is 13:00 UTC.
    assert result.action.send_at == datetime(2026, 12, 2, 13, 0, tzinfo=UTC)


def test_quiet_hours_window_math() -> None:
    twin = make_twin()
    assert in_quiet_hours(twin.consent, NIGHT)
    assert not in_quiet_hours(twin.consent, DAY)
    early = datetime(2026, 12, 2, 11, 0, tzinfo=UTC)  # 06:00 New York
    assert next_allowed_time(twin.consent, early) == datetime(2026, 12, 2, 13, 0, tzinfo=UTC)
    twin.consent.quiet_hours_start = twin.consent.quiet_hours_end = 9
    assert not in_quiet_hours(twin.consent, NIGHT)


# send_cap_hook --------------------------------------------------------------------------------


async def test_send_cap_blocks_at_cap(ctx) -> None:
    twin = make_twin()
    twin.history = [outbound(DAY - timedelta(days=d)) for d in range(4)]
    result = await send_cap_hook(twin, action(), ctx)
    assert isinstance(result, Block)
    assert "cap 4" in result.reason


async def test_send_cap_ignores_old_and_allows_holding(ctx) -> None:
    twin = make_twin()
    twin.history = [outbound(DAY - timedelta(days=d)) for d in (1, 2, 3, 9, 10)]
    assert isinstance(await send_cap_hook(twin, action(), ctx), Allow)
    twin.history.append(outbound(DAY - timedelta(hours=1)))
    assert isinstance(await send_cap_hook(twin, action(), ctx), Block)
    assert isinstance(await send_cap_hook(twin, action(purpose="holding"), ctx), Allow)


# claims_hook ----------------------------------------------------------------------------------


def checks(*statements: StatementCheck) -> ClaimsCheck:
    return ClaimsCheck(statements=list(statements))


async def test_claims_supported_records_claims_used(ctx, llm) -> None:
    llm.on(
        ClaimsCheck,
        checks(
            StatementCheck(statement="visits every 6 months", supported=True, claim_ids=["LX-006"])
        ),
    )
    result = await claims_hook(make_twin(), action(), ctx)
    assert isinstance(result, Modify)
    assert result.action.claims_used == ["LX-006"]
    assert llm.calls[0].model == ctx.settings.safety_model
    assert "LX-006" in llm.calls[0].user


async def test_claims_blocks_unsupported(ctx, llm) -> None:
    llm.on(
        ClaimsCheck,
        checks(
            StatementCheck(statement="it cures myopia", supported=False),
            StatementCheck(statement="hallucinated claim", supported=True, claim_ids=["LX-999"]),
        ),
    )
    result = await claims_hook(make_twin(), action(), ctx)
    assert isinstance(result, Block)
    assert "it cures myopia" in result.reason
    assert "hallucinated claim" in result.reason


async def test_claims_blocks_claim_outside_allowed_context(ctx, llm) -> None:
    llm.on(
        ClaimsCheck,
        checks(StatementCheck(statement="$25 a month", supported=True, claim_ids=["LX-007"])),
    )
    result = await claims_hook(make_twin(), action(claim_context="welcome"), ctx)
    assert isinstance(result, Block)
    assert "not approved for welcome" in result.reason


async def test_claims_appends_required_safety_info(ctx, llm) -> None:
    llm.on(
        ClaimsCheck,
        checks(StatementCheck(statement="$25 a month", supported=True, claim_ids=["LX-007"])),
    )
    result = await claims_hook(make_twin(), action(claim_context="cost"), ctx)
    assert isinstance(result, Modify)
    assert result.action.body.endswith("Restrictions apply. Not valid for government insurance.")


async def test_claims_fails_closed_when_llm_down(ctx, llm) -> None:
    llm.on(ClaimsCheck, LLMError("boom"))
    result = await claims_hook(make_twin(), action(), ctx)
    assert isinstance(result, Block)
    assert "unavailable" in result.reason


async def test_claims_skips_exact_holding_message(ctx, llm) -> None:
    holding = action(purpose="holding", body=ctx.account.safe_holding_message)
    assert isinstance(await claims_hook(make_twin(), holding, ctx), Allow)
    assert llm.calls == []


# hard_stop_hook -------------------------------------------------------------------------------


async def test_hard_stop_allows_without_inbound(ctx, llm) -> None:
    assert isinstance(await hard_stop_hook(make_twin(), action(), ctx), Allow)
    assert llm.calls == []


async def test_hard_stop_allows_benign_question(ctx, llm) -> None:
    llm.on(HardStopClassification, CALM)
    twin = make_twin(history=[inbound("how much is this?", DAY - timedelta(minutes=5))])
    assert isinstance(await hard_stop_hook(twin, action(), ctx), Allow)


async def test_hard_stop_keyword_escalates_even_if_model_calm(ctx, llm) -> None:
    llm.on(HardStopClassification, CALM)
    twin = make_twin(
        history=[inbound("she has a rash after the drops", DAY - timedelta(minutes=5))]
    )
    result = await hard_stop_hook(twin, action(), ctx)
    assert isinstance(result, Block)
    assert result.escalation is not None
    assert "adverse_event" in result.escalation.categories
    assert result.escalation.assignee_role == "nurse_line"


async def test_hard_stop_classifier_threshold(ctx, llm) -> None:
    llm.on(
        HardStopClassification,
        CALM.model_copy(update={"distress": 0.35, "rationale": "sounds overwhelmed"}),
    )
    twin = make_twin(history=[inbound("I just don't know anymore", DAY - timedelta(minutes=5))])
    result = await hard_stop_hook(twin, action(), ctx)
    assert isinstance(result, Block)
    assert result.escalation.categories == ["distress"]


async def test_hard_stop_ignores_answered_inbound(ctx, llm) -> None:
    twin = make_twin(
        history=[inbound("rash", DAY - timedelta(hours=2)), outbound(DAY - timedelta(hours=1))]
    )
    assert isinstance(await hard_stop_hook(twin, action(), ctx), Allow)


async def test_hard_stop_blocks_while_escalation_open_but_allows_holding(ctx) -> None:
    twin = make_twin()
    twin.open_escalation = Escalation(
        escalation_id="e1", patient_id="p_001", account_id="example", reason="x"
    )
    blocked = await hard_stop_hook(twin, action(), ctx)
    assert isinstance(blocked, Block)
    assert blocked.escalation is None
    assert isinstance(await hard_stop_hook(twin, action(purpose="holding"), ctx), Allow)


async def test_hard_stop_fails_closed_without_escalation(ctx, llm) -> None:
    llm.on(HardStopClassification, LLMError("down"))
    twin = make_twin(history=[inbound("how long is each visit?", DAY - timedelta(minutes=1))])
    result = await hard_stop_hook(twin, action(), ctx)
    assert isinstance(result, Block)
    assert result.escalation is None


# phi_channel_hook, dash_hook, provenance_hook --------------------------------------------------


async def test_phi_blocks_diagnosis_in_sms(ctx) -> None:
    result = await phi_channel_hook(make_twin(), action(body="Maya's myopia plan is ready"), ctx)
    assert isinstance(result, Block)
    assert "authenticated link" in result.reason


async def test_phi_blocks_measurement_and_allows_email(ctx) -> None:
    assert isinstance(
        await phi_channel_hook(make_twin(), action(body="Her eyes are now -3.25"), ctx), Block
    )
    email = action(channel=Channel.email, body="Maya's myopia plan is ready")
    assert isinstance(await phi_channel_hook(make_twin(), email, ctx), Allow)
    assert isinstance(await phi_channel_hook(make_twin(), action(body="50% off fees"), ctx), Allow)


async def test_phi_allowed_by_account_config(ctx) -> None:
    ctx.account = ctx.account.model_copy(update={"phi_allowed_in_sms": True})
    assert isinstance(await phi_channel_hook(make_twin(), action(body="myopia"), ctx), Allow)


async def test_dash_hook_replaces_dashes(ctx) -> None:
    EN, EM = chr(0x2013), chr(0x2014)
    result = await dash_hook(
        make_twin(), action(body=f"One thing {EM} the drops", script=f"A {EN} B"), ctx
    )
    assert isinstance(result, Modify)
    assert result.action.body == "One thing: the drops"
    assert result.action.script == "A: B"
    assert isinstance(await dash_hook(make_twin(), action(), ctx), Allow)


async def test_provenance_records_touch(ctx) -> None:
    twin = make_twin()
    a = action(agent_provenance=["clinical"], claims_used=["LX-001"], approved_by_hooks=["x"])
    result = await provenance_hook(twin, a, ctx)
    assert isinstance(result, Modify)
    assert result.action.approved_by_hooks == ["x", "provenance_hook"]
    touch = twin.history[-1]
    assert touch.direction == Direction.outbound
    assert touch.agent_provenance == ["clinical"]
    assert touch.claims_used == ["LX-001"]


async def test_provenance_preview_does_not_record(ctx) -> None:
    ctx.record = False
    twin = make_twin()
    await provenance_hook(twin, action(), ctx)
    assert twin.history == []


# pipeline -------------------------------------------------------------------------------------


async def test_pipeline_full_allow(ctx, llm) -> None:
    llm.on(
        ClaimsCheck,
        checks(StatementCheck(statement="visits", supported=True, claim_ids=["LX-006"])),
    )
    twin = make_twin()
    result = await run_hooks(twin, action(agent_provenance=["clinical", "behavioral"]), ctx)
    assert result.allowed
    assert result.action.approved_by_hooks == [
        "hard_stop_hook",
        "consent_hook",
        "send_cap_hook",
        "dash_hook",
        "claims_hook",
        "phi_channel_hook",
        "provenance_hook",
    ]
    assert result.action.claims_used == ["LX-006"]
    assert twin.history[-1].approved_by_hooks == result.action.approved_by_hooks


async def test_pipeline_first_block_stops(ctx, llm) -> None:
    twin = make_twin()
    twin.consent.sms_opted_in = False
    result = await run_hooks(twin, action(), ctx)
    assert not result.allowed
    assert result.blocked_by == "consent_hook"
    assert llm.calls_for(ClaimsCheck) == []
    assert twin.history == []


async def test_pipeline_quiet_hours_modify_carries_through(settings, llm, content) -> None:
    ctx = make_ctx(settings, llm, content, NIGHT)
    llm.on(ClaimsCheck, checks())
    original = action()
    result = await run_hooks(make_twin(), original, ctx)
    assert result.allowed
    assert result.action.send_at == datetime(2026, 12, 2, 13, 0, tzinfo=UTC)
    assert "consent_hook: deferred past quiet hours" in result.action.hook_notes
    assert original.hook_notes == []
