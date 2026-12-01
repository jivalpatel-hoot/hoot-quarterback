"""The last step of a send: hand an approved action to Hoot."""

from __future__ import annotations

import logging
from typing import Literal, Protocol

from pydantic import BaseModel

from quarterback.actions import ProposedAction
from tools.hoot_client import HootClient, HootClientError

log = logging.getLogger(__name__)


class DispatchResult(BaseModel):
    status: Literal["sent", "dry_run", "failed"]
    hoot_message_id: str | None = None
    error: str | None = None


class Dispatcher(Protocol):
    async def dispatch(self, action: ProposedAction, dry_run: bool) -> DispatchResult: ...


class HootDispatcher:
    def __init__(self, hoot: HootClient) -> None:
        self.hoot = hoot

    async def dispatch(self, action: ProposedAction, dry_run: bool) -> DispatchResult:
        if dry_run:
            return DispatchResult(status="dry_run")
        if "provenance_hook" not in action.approved_by_hooks:
            # Defense in depth: an action that skipped the hooks must never reach Hoot.
            raise RuntimeError("refusing to dispatch an action that did not pass the hooks")
        try:
            msg = await self.hoot.send_message(
                action.patient_id,
                action.channel,
                action.body,
                action.video_ref,
                idempotency_key=action.action_id,
            )
        except HootClientError as exc:
            log.error(
                "dispatch failed",
                extra={
                    "patient_id": action.patient_id,
                    "action_id": action.action_id,
                    "status": exc.status,
                },
            )
            return DispatchResult(status="failed", error=str(exc))
        return DispatchResult(status="sent", hoot_message_id=msg.id)
