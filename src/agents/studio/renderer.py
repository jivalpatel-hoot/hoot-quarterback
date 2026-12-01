"""Renders a script with the doctor's avatar on Synthesia. Identical scripts render once."""

from __future__ import annotations

import asyncio
import hashlib

from pydantic import BaseModel
from sqlalchemy import Engine, insert, select, update

from quarterback.twin import utcnow
from tools.db import render_cache
from tools.synthesia_client import SynthesiaClient


def cache_key(script: str, avatar_id: str) -> str:
    return hashlib.sha256(f"{avatar_id}\n{script}".encode()).hexdigest()


class RenderResult(BaseModel):
    cache_key: str
    synthesia_video_id: str | None
    download_url: str | None
    hoot_video_ref: str | None = None
    cached: bool = False
    seconds: float | None = None


class Renderer:
    def __init__(
        self,
        synthesia: SynthesiaClient,
        engine: Engine,
        *,
        poll_seconds: float = 10.0,
        timeout_seconds: float = 1800.0,
    ) -> None:
        self.synthesia = synthesia
        self.engine = engine
        self.poll_seconds = poll_seconds
        self.timeout_seconds = timeout_seconds

    def cached(self, key: str) -> RenderResult | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(render_cache).where(render_cache.c.cache_key == key)).first()
        if row is None or row.hoot_video_ref is None:
            return None
        return RenderResult(
            cache_key=key,
            synthesia_video_id=row.synthesia_video_id,
            download_url=None,
            hoot_video_ref=row.hoot_video_ref,
            cached=True,
        )

    async def render(self, script: str, avatar_id: str, title: str) -> RenderResult:
        key = cache_key(script, avatar_id)
        hit = await asyncio.to_thread(self.cached, key)
        if hit:
            return hit
        created = await self.synthesia.create_video(script, avatar_id, title)
        done = await self.synthesia.wait_until_complete(
            created.id, poll_seconds=self.poll_seconds, timeout_seconds=self.timeout_seconds
        )
        return RenderResult(
            cache_key=key,
            synthesia_video_id=done.id,
            download_url=done.download,
            seconds=done.duration,
        )

    def remember(self, result: RenderResult) -> None:
        """Store the Hoot video ref once published, so the same script is never re-rendered."""
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(render_cache.c.cache_key).where(render_cache.c.cache_key == result.cache_key)
            ).first()
            values = {
                "synthesia_video_id": result.synthesia_video_id,
                "hoot_video_ref": result.hoot_video_ref,
            }
            if exists:
                conn.execute(
                    update(render_cache)
                    .where(render_cache.c.cache_key == result.cache_key)
                    .values(**values)
                )
            else:
                conn.execute(
                    insert(render_cache).values(
                        cache_key=result.cache_key, created_at=utcnow(), **values
                    )
                )
