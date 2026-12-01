"""Async client for the Synthesia video API.

SYNTHESIA-API-ASSUMPTION: shaped on Synthesia's v2 REST API (POST /videos, GET /videos/{id},
API key in the Authorization header, status "complete" with a "download" URL). Verify field
names against the current Synthesia docs before production use.

Scripts contain PHI (the patient's first name). Synthesia is an approved processor under
CLAUDE.md. Scripts are never logged.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict

log = logging.getLogger(__name__)


class SynthesiaError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class SynthesiaVideo(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    status: str
    download: str | None = None
    duration: float | None = None


class SynthesiaClient:
    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.synthesia.io/v2",
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": api_key, "Accept": "application/json"},
            timeout=timeout,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def create_video(
        self, script: str, avatar_id: str, title: str, *, background: str = "off_white"
    ) -> SynthesiaVideo:
        payload: dict[str, Any] = {
            "test": False,
            "title": title,
            "visibility": "private",
            "input": [{"scriptText": script, "avatar": avatar_id, "background": background}],
        }
        resp = await self._client.post("/videos", json=payload)
        return self._parse(resp, "create_video")

    async def get_video(self, video_id: str) -> SynthesiaVideo:
        resp = await self._client.get(f"/videos/{video_id}")
        return self._parse(resp, "get_video")

    async def wait_until_complete(
        self, video_id: str, *, poll_seconds: float = 10.0, timeout_seconds: float = 1800.0
    ) -> SynthesiaVideo:
        waited = 0.0
        while True:
            video = await self.get_video(video_id)
            if video.status == "complete":
                return video
            if video.status in ("failed", "rejected", "error"):
                raise SynthesiaError(f"render {video.status}")
            if waited >= timeout_seconds:
                raise SynthesiaError("render timed out")
            await asyncio.sleep(poll_seconds)
            waited += poll_seconds

    @staticmethod
    def _parse(resp: httpx.Response, op: str) -> SynthesiaVideo:
        log.info("synthesia request", extra={"op": op, "status": resp.status_code})
        if not resp.is_success:
            raise SynthesiaError(f"Synthesia {op} returned {resp.status_code}", resp.status_code)
        return SynthesiaVideo.model_validate(resp.json())
