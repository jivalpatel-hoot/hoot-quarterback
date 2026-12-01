"""Decision worker: pulls Signals off the queue and runs the orchestrator on each."""

from __future__ import annotations

import asyncio
import logging

from quarterback.orchestrator import Orchestrator
from quarterback.signals import SignalQueue

log = logging.getLogger(__name__)


async def run_worker(
    queue: SignalQueue, orchestrator: Orchestrator, stop: asyncio.Event | None = None
) -> None:
    stop = stop or asyncio.Event()
    while not stop.is_set():
        get = asyncio.ensure_future(queue.get())
        stopper = asyncio.ensure_future(stop.wait())
        done, _ = await asyncio.wait({get, stopper}, return_when=asyncio.FIRST_COMPLETED)
        if get not in done:
            get.cancel()
            break
        stopper.cancel()
        signal = get.result()
        try:
            await orchestrator.handle(signal)
        except Exception:
            log.exception("wake failed", extra=signal.log_fields())
        finally:
            queue.task_done()
