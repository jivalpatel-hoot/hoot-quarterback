"""FastAPI app that receives Hoot webhooks.

POST /hoot/events verifies the signature, normalizes each event into a Signal, puts it on the
signal queue and returns 200 immediately. All reasoning happens in the worker, not here.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from quarterback.config import Settings, get_settings
from quarterback.signals import (
    EventNormalizationError,
    InMemorySignalQueue,
    SignalQueue,
    normalize_hoot_event,
)
from webhooks.signature import SIGNATURE_HEADER, TIMESTAMP_HEADER, verify_signature

log = logging.getLogger(__name__)


def create_app(queue: SignalQueue | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="hoot-quarterback webhooks")
    app.state.queue = queue or InMemorySignalQueue()
    app.state.settings = settings

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/hoot/events")
    async def hoot_events(request: Request) -> dict[str, Any]:
        body = await request.body()
        if not verify_signature(
            settings.hoot_webhook_secret,
            body,
            request.headers.get(SIGNATURE_HEADER),
            request.headers.get(TIMESTAMP_HEADER),
        ):
            raise HTTPException(status_code=401, detail="invalid signature")
        try:
            parsed = json.loads(body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid json") from exc

        # HOOT-API-ASSUMPTION: a delivery is one event object or {"events": [...]}.
        events = parsed.get("events", [parsed]) if isinstance(parsed, dict) else parsed
        accepted = 0
        rejected = 0
        for event in events:
            try:
                signal = normalize_hoot_event(event)
            except EventNormalizationError:
                rejected += 1
                continue
            await app.state.queue.put(signal)
            log.info("signal queued", extra=signal.log_fields())
            accepted += 1
        return {"accepted": accepted, "rejected": rejected}

    return app


app = create_app()
