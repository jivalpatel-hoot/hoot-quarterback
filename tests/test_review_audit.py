import csv
import io
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agents.base import Move
from audit.review import AccountSettingsStore, ReviewGate, ReviewService, ReviewStore
from audit.services import AuditServices
from hooks.claims import ClaimsCheck, StatementCheck
from hooks.hard_stop import HardStopClassification
from quarterback.signals import Signal, SignalKind, normalize_hoot_event
from quarterback.twin import Stage
from tests.orchestrator_harness import build_harness
from webhooks.app import create_app

FIXTURES = Path(__file__).parent / "fixtures" / "hoot_events"
T0 = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
CALM = HardStopClassification(
    clinical_question=0.0, distress=0.0, adverse_event=0.0, complaint=0.0, human_request=0.0
)
AUTH = ("reviewer", "s3cret-pass")


def fixture(name: str) -> Signal:
    return normalize_hoot_event(json.loads((FIXTURES / f"{name}.json").read_text()))


def claims(system: str, user: str) -> ClaimsCheck:
    text = user.split("PROPOSED PATIENT MESSAGE")[1]
    if "cures" in text:
        return ClaimsCheck(statements=[StatementCheck(statement="it cures it", supported=False)])
    return ClaimsCheck(
        statements=[StatementCheck(statement="visits", supported=True, claim_ids=["LX-006"])]
    )


@pytest.fixture
def world(engine, settings, content, llm):
    llm.on(HardStopClassification, CALM).on(ClaimsCheck, claims)
    settings = settings.model_copy(update={"audit_username": AUTH[0], "audit_password": AUTH[1]})
    account_settings = AccountSettingsStore(engine, content)
    queue = ReviewStore(engine)
    gate = ReviewGate(account_settings, queue)
    h = build_harness(engine, settings, content, llm, T0, review=gate)
    review = ReviewService(
        settings=settings,
        store=h.store,
        queue=queue,
        escalations=h.escalations,
        decisions=h.decisions,
        content=content,
        llm=llm,
        dispatcher=h.dispatcher,
        clock=h.clock,
    )
    audit = AuditServices(h.store, h.decisions, h.escalations, queue, account_settings, review)
    app = create_app(settings=settings, audit=audit)
    return h, review, queue, account_settings, TestClient(app)


# Review mode ---------------------------------------------------------------------------------


async def test_review_mode_holds_then_approve_sends(world) -> None:
    h, review, queue, account_settings, _ = world
    assert account_settings.review_mode("example")  # example.yaml defaults to on

    rec = await h.orchestrator.handle(fixture("enrollment"))
    assert rec.outcome == "held_for_review"
    assert h.dispatcher.sent == []
    twin = h.store.get_twin("p_001")
    assert not any(t.direction.value == "outbound" for t in twin.history)

    [item] = queue.list()
    assert item.hook_outcomes[-1]["hook"] == "provenance_hook"
    done = await review.approve(item.item_id, "reviewer")
    assert done.status == "sent"
    assert len(h.dispatcher.sent) == 1
    sent = h.dispatcher.sent[0]
    assert "reviewer:reviewer" in sent.agent_provenance
    twin = h.store.get_twin("p_001")
    assert sum(t.direction.value == "outbound" for t in twin.history) == 1
    assert h.decisions.for_patient("p_001")[-1].signal_kind == "review_approval"


async def test_approve_with_edit_is_rechecked(world) -> None:
    h, review, queue, _, _ = world
    await h.orchestrator.handle(fixture("enrollment"))
    [item] = queue.list()

    blocked = await review.approve(item.item_id, "reviewer", edited_body="Hi Maya: it cures it.")
    assert blocked.status == "blocked"
    assert "claims_hook" in blocked.note
    assert h.dispatcher.sent == []


async def test_approve_with_valid_edit_sends_edit(world) -> None:
    h, review, queue, _, _ = world
    await h.orchestrator.handle(fixture("enrollment"))
    [item] = queue.list()
    edited = "Hi Maya: Dr. Rivera here. Visits are usually every 6 months. Any questions?"
    done = await review.approve(item.item_id, "reviewer", edited_body=edited)
    assert done.status == "sent"
    assert h.dispatcher.sent[0].body == edited
    assert done.edited_body == edited


async def test_reject_path(world) -> None:
    h, review, queue, _, _ = world
    await h.orchestrator.handle(fixture("enrollment"))
    [item] = queue.list()
    rejected = await review.reject(item.item_id, "reviewer", "tone is off")
    assert rejected.status == "rejected"
    assert h.dispatcher.sent == []
    assert queue.list() == []
    with pytest.raises(Exception, match="already rejected"):
        await review.approve(item.item_id, "reviewer")
    assert h.decisions.for_patient("p_001")[-1].outcome == "rejected"


async def test_review_mode_off_sends_directly(world) -> None:
    h, _, queue, account_settings, _ = world
    account_settings.set_review_mode("example", False, "ops")
    rec = await h.orchestrator.handle(fixture("enrollment"))
    assert rec.outcome == "sent"
    assert queue.list() == []


async def test_resolve_escalation_resumes_journey(world) -> None:
    h, review, _, account_settings, _ = world
    account_settings.set_review_mode("example", False, "ops")
    await h.orchestrator.handle(fixture("enrollment"))
    h.clock.now = T0 + timedelta(hours=1)
    reply = Signal(
        signal_id="r1",
        patient_id="p_001",
        kind=SignalKind.reply,
        payload={"body": "she has a rash", "channel": "sms"},
    )
    rec = await h.orchestrator.handle(reply)
    assert rec.move == Move.escalate
    esc_id = rec.escalation_id

    h.clock.now = T0 + timedelta(hours=2)
    twin = await review.resolve_escalation(esc_id, "nurse", "called parent, all fine")
    assert twin.open_escalation is None
    assert twin.stage == Stage.enrolled
    assert twin.timer_reason == "escalation_resolved"
    assert h.escalations.list() == []
    assert h.escalations.get(esc_id).resolution_note == "nurse: called parent, all fine"

    # The old rash message no longer blocks sends.
    h.clock.now = twin.timer_at
    rec = await h.orchestrator.handle(
        Signal(signal_id="t1", patient_id="p_001", kind=SignalKind.timer)
    )
    assert rec.move == Move.send and rec.outcome == "sent"


# Audit API and dashboard ----------------------------------------------------------------------


def test_audit_requires_login(world) -> None:
    *_, client = world
    assert client.get("/audit/patients").status_code == 401
    assert client.get("/audit/patients", auth=("reviewer", "wrong")).status_code == 401
    assert client.get("/audit/ui/patients").status_code == 401


def test_audit_disabled_without_credentials(engine, settings) -> None:
    client = TestClient(create_app(settings=settings))
    assert client.get("/audit/patients", auth=AUTH).status_code == 503


async def test_audit_endpoints_and_csv(world) -> None:
    h, _review, _queue, account_settings, client = world
    account_settings.set_review_mode("example", False, "ops")
    await h.orchestrator.handle(fixture("enrollment"))

    patients = client.get("/audit/patients", params={"stage": "enrolled"}, auth=AUTH).json()
    assert [p["patient_id"] for p in patients] == ["p_001"]

    tl = client.get("/audit/patients/p_001/timeline", auth=AUTH).json()
    kinds = [e["type"] for e in tl["timeline"]]
    assert "decision" in kinds and "touch" in kinds
    decision = next(e for e in tl["timeline"] if e["type"] == "decision")
    assert decision["hook_results"] and decision["agents_consulted"]
    assert client.get("/audit/patients/nope/timeline", auth=AUTH).status_code == 404

    assert client.get("/audit/escalations", auth=AUTH).json() == []

    resp = client.get("/audit/accounts/example/provenance.csv", auth=AUTH)
    assert resp.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(resp.text)))
    assert rows[0]["claims_used"] == "LX-006"
    assert rows[0]["approved_by_hooks"].endswith("provenance_hook")
    assert rows[0]["body"].startswith("Hi Maya")


async def test_dashboard_pages_and_actions(world) -> None:
    h, _, queue, account_settings, client = world
    await h.orchestrator.handle(fixture("enrollment"))

    page = client.get("/audit/ui/patients", auth=AUTH)
    assert page.status_code == 200 and "p_001" in page.text
    assert "every send is held for review" in page.text
    assert client.get("/audit/ui/patients/p_001", auth=AUTH).status_code == 200
    assert client.get("/audit/ui/escalations", auth=AUTH).status_code == 200

    review_page = client.get("/audit/ui/review", auth=AUTH)
    assert review_page.status_code == 200
    csrf = re.search(r'name="csrf" value="([0-9a-f]+)"', review_page.text).group(1)
    [item] = queue.list()

    bad = client.post(
        f"/audit/ui/review/{item.item_id}/approve",
        data={"body": item.action["body"], "csrf": "forged"},
        auth=AUTH,
        follow_redirects=False,
    )
    assert bad.status_code == 403
    ok = client.post(
        f"/audit/ui/review/{item.item_id}/approve",
        data={"body": item.action["body"], "csrf": csrf},
        auth=AUTH,
        follow_redirects=False,
    )
    assert ok.status_code == 303
    assert len(h.dispatcher.sent) == 1

    toggle = client.post(
        "/audit/ui/accounts/example/review-mode",
        data={"on": "false", "csrf": csrf},
        auth=AUTH,
        follow_redirects=False,
    )
    assert toggle.status_code == 303
    assert account_settings.review_mode("example") is False


def test_templates_have_no_dashes() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "audit" / "templates"
    for path in root.glob("*.html"):
        text = path.read_text()
        assert chr(0x2013) not in text and chr(0x2014) not in text, path.name
