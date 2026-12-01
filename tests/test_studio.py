import json
from collections import Counter

import httpx
import pytest

from agents.base import Move
from agents.studio.publisher import Publisher
from agents.studio.renderer import Renderer, cache_key
from agents.studio.script_writer import ScriptDraft
from agents.studio.studio import Studio, StudioError
from hooks.claims import ClaimsCheck, StatementCheck
from quarterback.brief import Brief
from quarterback.signals import Signal, SignalKind
from tests.conftest import make_twin
from tools.hoot_client import HootClient
from tools.synthesia_client import SynthesiaClient

SCRIPT = (
    "Maya, this is Dr. Rivera with a quick note about your child's eyes. Lumivex is a "
    "once-nightly eye drop used to slow the progression of nearsightedness in children ages "
    "6 to 12. You use one drop in each eye at bedtime, and it does not replace glasses. "
    "Follow-up visits are usually every 6 months so we can measure how the eyes are changing. "
    "Starting earlier gives the treatment more time to work while the eyes are still growing. "
    "If you have questions, I am glad to help. Your next step: reply to this message to pick "
    "a time that works for your family."
)
GENERIC = SCRIPT.replace("Maya, this is", "This is")


class FakeVendors:
    """Synthesia and Hoot behind httpx.MockTransport."""

    def __init__(self) -> None:
        self.calls: Counter[str] = Counter()
        self.polls_before_done = 2
        self.scripts: list[str] = []

    def synthesia(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v2/videos":
            self.calls["synthesia_create"] += 1
            body = json.loads(request.content)
            self.scripts.append(body["input"][0]["scriptText"])
            assert body["input"][0]["avatar"] == "avatar_rivera"
            assert body["visibility"] == "private"
            return httpx.Response(
                201, json={"id": f"syn_{self.calls['synthesia_create']}", "status": "in_progress"}
            )
        self.calls["synthesia_get"] += 1
        vid = request.url.path.rsplit("/", 1)[-1]
        if self.calls["synthesia_get"] % (self.polls_before_done + 1):
            return httpx.Response(200, json={"id": vid, "status": "in_progress"})
        return httpx.Response(
            200,
            json={
                "id": vid,
                "status": "complete",
                "download": f"https://cdn.test/{vid}.mp4",
                "duration": 42.0,
            },
        )

    def hoot(self, request: httpx.Request) -> httpx.Response:
        self.calls["hoot_upload"] += 1
        body = json.loads(request.content)
        assert body["source_url"].startswith("https://cdn.test/")
        assert body["service_id"] == "default"
        return httpx.Response(
            201, json={"id": f"hv_{self.calls['hoot_upload']}", "status": "ready"}
        )


@pytest.fixture
def vendors() -> FakeVendors:
    return FakeVendors()


@pytest.fixture
def studio(settings, llm, content, engine, vendors) -> Studio:
    settings = settings.model_copy(update={"synthesia_avatar_id": "avatar_rivera"})
    synthesia = SynthesiaClient(
        "key", "https://api.synthesia.io/v2", transport=httpx.MockTransport(vendors.synthesia)
    )
    hoot = HootClient("https://hoot.test", "key", transport=httpx.MockTransport(vendors.hoot))
    renderer = Renderer(synthesia, engine, poll_seconds=0, timeout_seconds=5)
    return Studio(settings, llm, content, engine, renderer, Publisher(hoot))


def supported(*ids: str) -> ClaimsCheck:
    return ClaimsCheck(
        statements=[StatementCheck(statement=i, supported=True, claim_ids=[i]) for i in ids]
    )


def brief(**kw) -> Brief:
    base = {
        "move": Move.send,
        "what_to_say": "explain the nightly drops",
        "video_needed": True,
        "patient_specific": True,
        "claim_context": "education",
    }
    base.update(kw)
    return Brief(**base)


async def test_produce_renders_publishes_and_caches(studio, llm, vendors) -> None:
    llm.on(ScriptDraft, ScriptDraft(script=SCRIPT, claim_ids=["LX-001"]))
    llm.on(ClaimsCheck, supported("LX-001", "LX-003", "LX-005", "LX-006", "LX-009"))
    twin = make_twin()

    video = await studio.produce(brief(), twin)
    assert video.video_ref == "hv_1"
    assert video.claims_used == ["LX-001", "LX-003", "LX-005", "LX-006", "LX-009"]
    assert 0.3 < video.render_cost_estimate.minutes < 1.1
    assert vendors.calls["synthesia_create"] == 1
    assert vendors.calls["synthesia_get"] == 3  # polled until complete
    assert vendors.scripts[0] == SCRIPT

    # Identical script and avatar: never rendered twice.
    again = await studio.produce(brief(), twin)
    assert again.video_ref == "hv_1"
    assert again.cached
    assert vendors.calls["synthesia_create"] == 1
    assert vendors.calls["hoot_upload"] == 1


async def test_claims_block_gets_one_retry_with_statements_listed(studio, llm) -> None:
    drafts = iter([ScriptDraft(script=SCRIPT, claim_ids=[]), ScriptDraft(script=SCRIPT)])
    llm.on(ScriptDraft, lambda s, u: next(drafts))
    checks = iter(
        [
            ClaimsCheck(statements=[StatementCheck(statement="it cures myopia", supported=False)]),
            supported("LX-001"),
        ]
    )
    llm.on(ClaimsCheck, lambda s, u: next(checks))
    video = await studio.produce(brief(), make_twin(), dry_run=True)
    assert video.video_ref.startswith("dry_run:")
    writer_calls = llm.calls_for(ScriptDraft)
    assert len(writer_calls) == 2
    assert "Unsupported statements: it cures myopia" in writer_calls[1].user


async def test_fails_loudly_after_retry(studio, llm, vendors) -> None:
    llm.on(ScriptDraft, ScriptDraft(script=SCRIPT))
    llm.on(
        ClaimsCheck,
        ClaimsCheck(statements=[StatementCheck(statement="guaranteed results", supported=False)]),
    )
    with pytest.raises(StudioError, match="guaranteed results"):
        await studio.produce(brief(), make_twin())
    assert vendors.calls["synthesia_create"] == 0


async def test_writer_rules_enforced_in_code(studio, llm) -> None:
    bad = SCRIPT.replace("I am glad to help", "honestly, I am glad to help")
    drafts = iter([ScriptDraft(script=bad), ScriptDraft(script="Too short.")])
    llm.on(ScriptDraft, lambda s, u: next(drafts))
    llm.on(ClaimsCheck, supported("LX-001"))
    with pytest.raises(StudioError, match="words"):
        await studio.produce(brief(), make_twin(), dry_run=True)
    assert 'uses the word "honest"' in llm.calls_for(ScriptDraft)[1].user


async def test_dashes_become_colons(studio, llm) -> None:
    dashed = SCRIPT.replace("Your next step: reply", f"Your next step {chr(0x2014)} reply")
    llm.on(ScriptDraft, ScriptDraft(script=dashed))
    llm.on(ClaimsCheck, supported("LX-001"))
    video = await studio.produce(brief(), make_twin(), dry_run=True)
    assert chr(0x2014) not in video.script
    assert "Your next step: reply" in video.script


async def test_variant_reused_across_patients(studio, llm, vendors) -> None:
    llm.on(ScriptDraft, ScriptDraft(script=GENERIC))
    llm.on(ClaimsCheck, supported("LX-001"))
    welcome = brief(moment="welcome", patient_specific=False, claim_context="welcome")

    first = await studio.produce(welcome, make_twin("p_1", first_name="Maya"))
    second = await studio.produce(welcome, make_twin("p_2", first_name="Leo"))
    assert first.variant and second.variant
    assert second.cached and second.video_ref == first.video_ref
    assert vendors.calls["synthesia_create"] == 1
    assert len(llm.calls_for(ScriptDraft)) == 1
    assert "none (reusable video" in llm.calls_for(ScriptDraft)[0].user

    # Patient-specific content is never served from the variant cache.
    llm.on(ScriptDraft, ScriptDraft(script=SCRIPT))
    personal = await studio.produce(brief(moment="welcome"), make_twin("p_3"))
    assert not personal.variant
    assert vendors.calls["synthesia_create"] == 2


async def test_prerender_variants(studio, llm, vendors) -> None:
    llm.on(ScriptDraft, lambda s, u: ScriptDraft(script=GENERIC + f" ({len(llm.calls)})"))
    llm.on(ClaimsCheck, supported("LX-001"))
    out = await studio.prerender_variants(make_twin())
    assert set(out) == {"welcome", "cost", "first_dose_reminder"}
    assert vendors.calls["synthesia_create"] == 3


async def test_dry_run_calls_no_vendor(studio, llm, vendors) -> None:
    llm.on(ScriptDraft, ScriptDraft(script=SCRIPT))
    llm.on(ClaimsCheck, supported("LX-001"))
    video = await studio.produce(brief(), make_twin(), dry_run=True)
    assert video.video_ref == f"dry_run:{cache_key(SCRIPT, 'avatar_rivera')[:16]}"
    assert sum(vendors.calls.values()) == 0


async def test_compose_builds_video_action(studio, llm) -> None:
    studio.dry_run = True
    llm.on(ScriptDraft, ScriptDraft(script=SCRIPT))
    llm.on(ClaimsCheck, supported("LX-001"))
    twin = make_twin()
    signal = Signal(signal_id="s", patient_id="p_001", kind=SignalKind.timer)
    action = await studio.compose(brief(provenance=["clinical"]), twin, signal)
    assert action.kind == "video"
    assert action.script == SCRIPT
    assert action.video_ref.startswith("dry_run:")
    assert action.body == "Hi Maya: Dr. Ana Rivera recorded a short video for you."
    assert action.agent_provenance == ["clinical", "studio"]
    assert action.claims_used == ["LX-001"]
