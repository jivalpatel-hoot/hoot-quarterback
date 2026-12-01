"""Timer scheduler: wakes patients whose twin timer has come due."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from quarterback.signals import Signal, SignalKind, SignalQueue
from quarterback.twin import utcnow
from tools.state_store import StaleTwinError, StateStore

log = logging.getLogger(__name__)


async def emit_due_timers(store: StateStore, queue: SignalQueue, now: datetime) -> int:
    """Emit one timer Signal per due twin and clear its timer so it fires once."""
    emitted = 0
    for twin in await asyncio.to_thread(store.list_due_for_timer, now):
        due_at = twin.timer_at
        reason = twin.timer_reason
        twin.timer_at = None
        twin.timer_reason = None
        try:
            await asyncio.to_thread(store.save_twin, twin)
        except StaleTwinError:
            continue  # Someone else touched the twin; the next tick will see the fresh state.
        fired_for = (due_at or now).isoformat()
        signal = Signal(
            signal_id=f"timer:{twin.patient_id}:{fired_for}",
            patient_id=twin.patient_id,
            kind=SignalKind.timer,
            payload={"reason": reason, "due_at": fired_for},
        )
        await queue.put(signal)
        log.info("timer signal queued", extra=signal.log_fields())
        emitted += 1
    return emitted


async def run_timer_loop(
    store: StateStore,
    queue: SignalQueue,
    interval_seconds: int = 60,
    stop: asyncio.Event | None = None,
) -> None:
    stop = stop or asyncio.Event()
    while not stop.is_set():
        try:
            await emit_due_timers(store, queue, utcnow())
        except Exception:
            log.exception("timer tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_seconds)
        except TimeoutError:
            pass
