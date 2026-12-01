"""Publishes a rendered video to Hoot and returns the Hoot video ref."""

from __future__ import annotations

from tools.hoot_client import HootClient


class Publisher:
    def __init__(self, hoot: HootClient) -> None:
        self.hoot = hoot

    async def publish(self, download_url: str, title: str, service_id: str) -> str:
        video = await self.hoot.upload_video(download_url, title, service_id)
        return video.id
