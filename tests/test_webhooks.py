import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quarterback.config import Settings
from quarterback.signals import InMemorySignalQueue, SignalKind, normalize_hoot_event
from webhooks.app import create_app
from webhooks.signature import compute_signature, verify_signature

FIXTURES = Path(__file__).parent / "fixtures" / "hoot_events"
SECRET = "test-secret"


def load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.mark.parametrize(
    ("fixture", "kind"),
    [
        ("reply", SignalKind.reply),
        ("watch_event", SignalKind.watch_event),
        ("delivery_status", SignalKind.delivery_status),
        ("enrollment", SignalKind.enrollment),
        ("opt_out", SignalKind.opt_out),
        ("stop_reply", SignalKind.opt_out),
        ("system", SignalKind.system),
    ],
)
def test_normalize_each_kind(fixture: str, kind: SignalKind) -> None:
    signal = normalize_hoot_event(load(fixture))
    assert signal.kind == kind
    assert signal.patient_id == "p_001"
    assert signal.signal_id == load(fixture)["id"]


def test_normalized_payload_keeps_data() -> None:
    assert normalize_hoot_event(load("watch_event")).payload["watch_pct"] == 40.0
    assert normalize_hoot_event(load("reply")).payload["body"] == "how much is this?"


def test_log_fields_exclude_payload() -> None:
    fields = normalize_hoot_event(load("reply")).log_fields()
    assert "payload" not in fields
    assert "how much" not in json.dumps(fields)


def test_signature_roundtrip_and_tamper() -> None:
    body = b'{"a": 1}'
    sig = compute_signature(SECRET, body)
    assert verify_signature(SECRET, body, sig)
    assert not verify_signature(SECRET, b'{"a": 2}', sig)
    assert not verify_signature(SECRET, body, None)
    assert not verify_signature("", body, sig)


def test_signature_timestamp_tolerance() -> None:
    body = b"{}"
    ts = str(int(time.time()))
    sig = compute_signature(SECRET, body, ts)
    assert verify_signature(SECRET, body, sig, ts)
    old = str(int(time.time()) - 3600)
    assert not verify_signature(SECRET, body, compute_signature(SECRET, body, old), old)


@pytest.fixture
def client_and_queue() -> tuple[TestClient, InMemorySignalQueue]:
    queue = InMemorySignalQueue()
    app = create_app(
        queue=queue, settings=Settings(_env_file=None, hoot_webhook_secret=SECRET, run_worker=False)
    )
    return TestClient(app), queue


def post(client: TestClient, payload: object, secret: str = SECRET):
    body = json.dumps(payload).encode()
    return client.post(
        "/hoot/events",
        content=body,
        headers={"X-Hoot-Signature": compute_signature(secret, body)},
    )


def test_endpoint_queues_signal(client_and_queue) -> None:
    client, queue = client_and_queue
    resp = post(client, load("reply"))
    assert resp.status_code == 200
    assert resp.json() == {"accepted": 1, "rejected": 0}
    assert queue.qsize() == 1


def test_endpoint_batch_and_bad_event(client_and_queue) -> None:
    client, queue = client_and_queue
    resp = post(client, {"events": [load("reply"), load("watch_event"), {"type": "x"}]})
    assert resp.json() == {"accepted": 2, "rejected": 1}
    assert queue.qsize() == 2


def test_endpoint_rejects_bad_signature(client_and_queue) -> None:
    client, queue = client_and_queue
    assert post(client, load("reply"), secret="wrong").status_code == 401
    assert queue.qsize() == 0
