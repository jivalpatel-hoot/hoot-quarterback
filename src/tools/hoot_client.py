"""Async client for the Hoot platform REST API.

HOOT-API-ASSUMPTION: the paths, payloads and response shapes below are provisional. The real
API docs were not available when this was written. Every assumption is tagged so it can be
found and reconciled: grep for HOOT-API-ASSUMPTION.

PHI rule: request and response bodies are never logged. Logs carry method, path template,
status and ids only.
"""

from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict

from quarterback.twin import Channel

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


class HootClientError(Exception):
    """A failed Hoot call. Carries status and Hoot's error code, never the request body."""

    def __init__(self, message: str, status: int | None = None, code: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class _HootModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class HootPatient(_HootModel):
    id: str
    account_id: str | None = None
    first_name: str | None = None
    language: str | None = None
    channel_preference: str | None = None
    sms_opted_in: bool | None = None
    rcs_opted_in: bool | None = None
    email_opted_in: bool | None = None
    timezone: str | None = None


class HootMessage(_HootModel):
    id: str
    patient_id: str
    status: str = "queued"


class HootVideo(_HootModel):
    id: str
    status: str = "processing"
    url: str | None = None


class HootCampaignStep(_HootModel):
    id: str
    campaign_id: str


class HootWatchEvent(_HootModel):
    id: str
    patient_id: str
    video_id: str
    watch_pct: float
    occurred_at: datetime


class HootWebhook(_HootModel):
    id: str
    url: str
    events: list[str] = []


class HootClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int = 3,
        backoff_base: float = 0.5,
        timeout: float = 20.0,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            # HOOT-API-ASSUMPTION: bearer token auth.
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            timeout=timeout,
            transport=transport,
        )
        self._max_retries = max_retries
        self._backoff_base = backoff_base

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> HootClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    # Public API ---------------------------------------------------------------------------

    async def get_patient(self, patient_id: str) -> HootPatient:
        data = await self._request("GET", "/patients/{id}", path_args={"id": patient_id})
        return HootPatient.model_validate(data)

    async def enroll_patient(
        self, account_id: str, journey_id: str, patient: dict[str, Any]
    ) -> HootPatient:
        data = await self._request(
            "POST",
            "/patients",
            json={"account_id": account_id, "journey_id": journey_id, **patient},
        )
        return HootPatient.model_validate(data)

    async def send_message(
        self,
        patient_id: str,
        channel: Channel,
        body: str,
        video_ref: str | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> HootMessage:
        """Send one message. Pass idempotency_key (the action id) so retries never double-send."""
        payload: dict[str, Any] = {"patient_id": patient_id, "channel": channel.value, "body": body}
        if video_ref:
            payload["video_id"] = video_ref
        data = await self._request(
            "POST",
            "/messages",
            json=payload,
            patient_id=patient_id,
            idempotency_key=idempotency_key,
        )
        return HootMessage.model_validate(data)

    async def upload_video(self, file_or_url: str | Path, title: str, service_id: str) -> HootVideo:
        if isinstance(file_or_url, Path) or not str(file_or_url).startswith(
            ("http://", "https://")
        ):
            path = Path(file_or_url)
            with path.open("rb") as fh:
                content = fh.read()
            data = await self._request(
                "POST",
                "/videos",
                files={"file": (path.name, content, "video/mp4")},
                data={"title": title, "service_id": service_id},
            )
        else:
            data = await self._request(
                "POST",
                "/videos",
                json={"source_url": str(file_or_url), "title": title, "service_id": service_id},
            )
        return HootVideo.model_validate(data)

    async def create_campaign_step(
        self, campaign_id: str, step: dict[str, Any]
    ) -> HootCampaignStep:
        data = await self._request(
            "POST", "/campaigns/{id}/steps", path_args={"id": campaign_id}, json=step
        )
        return HootCampaignStep.model_validate(data)

    async def get_watch_events(self, patient_id: str, since: datetime) -> list[HootWatchEvent]:
        data = await self._request(
            "GET",
            "/patients/{id}/watch-events",
            path_args={"id": patient_id},
            params={"since": since.isoformat()},
        )
        items = data.get("items", data) if isinstance(data, dict) else data
        return [HootWatchEvent.model_validate(i) for i in items]

    async def register_webhook(self, url: str, events: list[str]) -> HootWebhook:
        data = await self._request("POST", "/webhooks", json={"url": url, "events": events})
        return HootWebhook.model_validate(data)

    # Transport ------------------------------------------------------------------------------

    async def _request(
        self,
        method: str,
        path_template: str,
        *,
        path_args: dict[str, str] | None = None,
        patient_id: str | None = None,
        idempotency_key: str | None = None,
        **kwargs: Any,
    ) -> Any:
        path = path_template.format(**(path_args or {}))
        # A POST is retried only with an idempotency key; otherwise a retry could double-send.
        # HOOT-API-ASSUMPTION: Hoot honors the Idempotency-Key header.
        retryable = method == "GET" or idempotency_key is not None
        if idempotency_key:
            kwargs["headers"] = {**kwargs.get("headers", {}), "Idempotency-Key": idempotency_key}
        attempt = 0
        while True:
            attempt += 1
            try:
                resp = await self._client.request(method, path, **kwargs)
            except httpx.TransportError as exc:
                if not retryable or attempt > self._max_retries:
                    log.warning(
                        "hoot request failed",
                        extra={"method": method, "path": path_template, "patient_id": patient_id},
                    )
                    raise HootClientError(f"network error calling {path_template}") from exc
                await self._sleep(attempt)
                continue

            if retryable and resp.status_code in RETRYABLE_STATUS and attempt <= self._max_retries:
                await self._sleep(attempt, resp.headers.get("retry-after"))
                continue

            log.info(
                "hoot request",
                extra={
                    "method": method,
                    "path": path_template,
                    "status": resp.status_code,
                    "patient_id": patient_id,
                },
            )
            if resp.is_success:
                return resp.json() if resp.content else {}
            code = None
            try:
                code = resp.json().get("code")
            except ValueError:
                pass
            raise HootClientError(
                f"Hoot {method} {path_template} returned {resp.status_code}",
                status=resp.status_code,
                code=code,
            )

    async def _sleep(self, attempt: int, retry_after: str | None = None) -> None:
        if retry_after and retry_after.isdigit():
            delay = float(retry_after)
        else:
            delay = self._backoff_base * (2 ** (attempt - 1)) + random.uniform(0, 0.1)  # noqa: S311
        await asyncio.sleep(min(delay, 30.0))
