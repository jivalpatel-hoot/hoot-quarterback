import json

import httpx
import pytest

from quarterback.twin import Channel
from tools.hoot_client import HootClient, HootClientError


def make_client(handler) -> HootClient:
    return HootClient(
        "https://hoot.test", "key", transport=httpx.MockTransport(handler), backoff_base=0
    )


async def test_get_patient_typed_and_retries_on_503() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        assert request.headers["Authorization"] == "Bearer key"
        if calls["n"] < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"id": "p_001", "first_name": "Maya", "extra": 1})

    async with make_client(handler) as client:
        patient = await client.get_patient("p_001")
    assert patient.id == "p_001"
    assert patient.first_name == "Maya"
    assert calls["n"] == 3


async def test_send_message_with_idempotency_key_retries() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(502)
        body = json.loads(request.content)
        assert body == {"patient_id": "p_001", "channel": "rcs", "body": "hi", "video_id": "v1"}
        return httpx.Response(201, json={"id": "m1", "patient_id": "p_001", "status": "queued"})

    async with make_client(handler) as client:
        msg = await client.send_message("p_001", Channel.rcs, "hi", "v1", idempotency_key="act_1")
    assert msg.id == "m1"
    assert len(seen) == 2
    assert all(r.headers["Idempotency-Key"] == "act_1" for r in seen)


async def test_post_without_idempotency_key_is_not_retried() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503)

    async with make_client(handler) as client:
        with pytest.raises(HootClientError):
            await client.send_message("p_001", Channel.sms, "hi")
    assert calls["n"] == 1


async def test_error_does_not_include_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"code": "invalid_channel", "detail": "secret stuff"})

    async with make_client(handler) as client:
        with pytest.raises(HootClientError) as exc_info:
            await client.send_message("p_001", Channel.sms, "Maya has myopia")
    err = exc_info.value
    assert err.status == 422
    assert err.code == "invalid_channel"
    assert "Maya" not in str(err)
    assert "secret" not in str(err)


async def test_upload_video_by_url_and_watch_events() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/videos":
            assert json.loads(request.content)["source_url"] == "https://cdn.test/v.mp4"
            return httpx.Response(201, json={"id": "vid_1", "status": "ready"})
        if request.url.path == "/patients/p_001/watch-events":
            assert "since" in request.url.params
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "w1",
                            "patient_id": "p_001",
                            "video_id": "vid_1",
                            "watch_pct": 55.5,
                            "occurred_at": "2026-12-01T10:00:00Z",
                        }
                    ]
                },
            )
        return httpx.Response(404)

    from datetime import UTC, datetime

    async with make_client(handler) as client:
        video = await client.upload_video("https://cdn.test/v.mp4", "Welcome", "svc_1")
        events = await client.get_watch_events("p_001", datetime(2026, 12, 1, tzinfo=UTC))
    assert video.id == "vid_1"
    assert events[0].watch_pct == 55.5


async def test_register_webhook_and_campaign_step() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/webhooks":
            return httpx.Response(201, json={"id": "wh1", "url": "https://qb.test/hoot/events"})
        return httpx.Response(201, json={"id": "s1", "campaign_id": "c1"})

    async with make_client(handler) as client:
        hook = await client.register_webhook("https://qb.test/hoot/events", ["message.received"])
        step = await client.create_campaign_step("c1", {"delay_hours": 24})
    assert hook.id == "wh1"
    assert step.campaign_id == "c1"
