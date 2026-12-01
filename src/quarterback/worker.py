"""Decision worker: pulls Signals off the queue and runs the orchestrator on each.

Wakes run concurrently (a video render can take minutes) up to max_concurrency. The
orchestrator's per-patient lock keeps one patient's wakes in arrival order.
"""

from __future__ import annotations

import asyncio
import logging

from quarterback.orchestrator import Orchestrator
from quarterback.signals import Signal, SignalQueue

log = logging.getLogger(__name__)


async def _run_one(
    signal: Signal, orchestrator: Orchestrator, queue: SignalQueue, slots: asyncio.Semaphore
) -> None:
    try:
        await orchestrator.handle(signal)
    except Exception:
        log.exception("wake failed", extra=signal.log_fields())
    finally:
        queue.task_done()
        slots.release()


async def run_worker(
    queue: SignalQueue,
    orchestrator: Orchestrator,
    stop: asyncio.Event | None = None,
    max_concurrency: int = 8,
) -> None:
    stop = stop or asyncio.Event()
    slots = asyncio.Semaphore(max_concurrency)
    running: set[asyncio.Task[None]] = set()
    while not stop.is_set():
        get = asyncio.ensure_future(queue.get())
        stopper = asyncio.ensure_future(stop.wait())
        done, _ = await asyncio.wait({get, stopper}, return_when=asyncio.FIRST_COMPLETED)
        if get not in done:
            get.cancel()
            break
        stopper.cancel()
        signal = get.result()
        await slots.acquire()
        task = asyncio.create_task(_run_one(signal, orchestrator, queue, slots))
        running.add(task)
        task.add_done_callback(running.discard)
    if running:
        await asyncio.gather(*running, return_exceptions=True)
