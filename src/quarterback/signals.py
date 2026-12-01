"""Signals: the normalized events that wake a patient's quarterback session."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

from pydantic import BaseModel, Field

from quarterback.twin import utcnow


class SignalKind(StrEnum):
    reply = "reply"
    watch_event = "watch_event"
    delivery_status = "delivery_status"
    enrollment = "enrollment"
    opt_out = "opt_out"
    system = "system"
    timer = "timer"


class Signal(BaseModel):
    signal_id: str
    patient_id: str
    kind: SignalKind
    payload: dict[str, Any] = Field(default_factory=dict)
    received_at: datetime = Field(default_factory=utcnow)
    source_event_type: str | None = None

    def log_fields(self) -> dict[str, str]:
        """Fields safe to log. The payload can contain PHI and is never logged."""
        return {"signal_id": self.signal_id, "patient_id": self.patient_id, "kind": self.kind}


# HOOT-API-ASSUMPTION: event type names and payload layout. Replace with the documented ones.
_EVENT_KIND_MAP: dict[str, SignalKind] = {
    "message.received": SignalKind.reply,
    "message.reply": SignalKind.reply,
    "video.watched": SignalKind.watch_event,
    "video.progress": SignalKind.watch_event,
    "message.status": SignalKind.delivery_status,
    "message.delivered": SignalKind.delivery_status,
    "message.failed": SignalKind.delivery_status,
    "patient.enrolled": SignalKind.enrollment,
    "patient.opted_out": SignalKind.opt_out,
    "consent.revoked": SignalKind.opt_out,
}

STOP_WORDS = re.compile(
    r"^\s*(stop|stopall|unsubscribe|cancel|end|quit|opt\s*out|alto|parar)\s*[.!]*\s*$",
    re.IGNORECASE,
)


def is_stop_message(text: str | None) -> bool:
    return bool(text and STOP_WORDS.match(text))


class EventNormalizationError(ValueError):
    pass


def normalize_hoot_event(event: dict[str, Any]) -> Signal:
    """Turn one Hoot webhook event into a Signal.

    HOOT-API-ASSUMPTION: events look like
    {"id": str, "type": str, "patient_id": str, "occurred_at": iso8601, "data": {...}}.
    """
    try:
        event_id = str(event["id"])
        event_type = str(event["type"])
        patient_id = str(event.get("patient_id") or event["data"]["patient_id"])
    except (KeyError, TypeError) as exc:
        raise EventNormalizationError("event missing id, type or patient_id") from exc

    data: dict[str, Any] = dict(event.get("data") or {})
    kind = _EVENT_KIND_MAP.get(event_type, SignalKind.system)
    if kind is SignalKind.reply and is_stop_message(data.get("body")):
        kind = SignalKind.opt_out
        data.setdefault("channel", data.get("channel"))
        data["via"] = "stop_keyword"

    payload: dict[str, Any] = {"occurred_at": event.get("occurred_at"), **data}
    return Signal(
        signal_id=event_id,
        patient_id=patient_id,
        kind=kind,
        payload=payload,
        source_event_type=event_type,
    )


class SignalQueue(Protocol):
    """Queue between the webhook receiver and the decision worker.

    The in-process implementation can be swapped for SQS or Redis without touching callers.
    """

    async def put(self, signal: Signal) -> None: ...

    async def get(self) -> Signal: ...

    def task_done(self) -> None: ...

    def qsize(self) -> int: ...


class InMemorySignalQueue:
    def __init__(self, maxsize: int = 0) -> None:
        self._queue: asyncio.Queue[Signal] = asyncio.Queue(maxsize=maxsize)

    async def put(self, signal: Signal) -> None:
        await self._queue.put(signal)

    async def get(self) -> Signal:
        return await self._queue.get()

    def task_done(self) -> None:
        self._queue.task_done()

    def qsize(self) -> int:
        return self._queue.qsize()

    async def join(self) -> None:
        await self._queue.join()
