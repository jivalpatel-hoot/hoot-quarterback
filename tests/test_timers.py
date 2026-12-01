from datetime import timedelta

from quarterback.signals import InMemorySignalQueue, SignalKind
from quarterback.timers import emit_due_timers
from quarterback.twin import utcnow
from tests.conftest import make_twin
from tools.state_store import StateStore


async def test_emit_due_timers_once(store: StateStore) -> None:
    now = utcnow()
    store.create_twin(make_twin("due", timer_at=now - timedelta(seconds=5), timer_reason="nudge"))
    store.create_twin(make_twin("not_due", timer_at=now + timedelta(hours=2)))
    queue = InMemorySignalQueue()

    assert await emit_due_timers(store, queue, now) == 1
    signal = await queue.get()
    assert signal.kind == SignalKind.timer
    assert signal.patient_id == "due"
    assert signal.payload["reason"] == "nudge"
    assert store.get_twin("due").timer_at is None

    # Second tick does not fire again.
    assert await emit_due_timers(store, queue, now) == 0
