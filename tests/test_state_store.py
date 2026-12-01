from datetime import timedelta

import pytest

from quarterback.twin import Direction, Stage, TouchKind, TouchRecord, utcnow
from tests.conftest import make_twin
from tools.state_store import StaleTwinError, StateStore, TwinExistsError, TwinNotFoundError


def test_create_and_get_roundtrip(store: StateStore) -> None:
    created = store.create_twin(make_twin())
    loaded = store.get_twin("p_001")
    assert loaded == created
    assert loaded.first_name == "Maya"
    with pytest.raises(TwinExistsError):
        store.create_twin(make_twin())


def test_get_missing(store: StateStore) -> None:
    with pytest.raises(TwinNotFoundError):
        store.get_twin("nope")


def test_append_touches(store: StateStore) -> None:
    store.create_twin(make_twin())
    store.append_touch(
        "p_001", TouchRecord(direction=Direction.outbound, kind=TouchKind.video, content_ref="v1")
    )
    store.append_touch(
        "p_001",
        TouchRecord(direction=Direction.inbound, kind=TouchKind.watch_event, watch_pct=40.0),
    )
    twin = store.get_twin("p_001")
    assert [t.kind for t in twin.history] == [TouchKind.video, TouchKind.watch_event]
    assert twin.history[1].watch_pct == 40.0


def test_update_scores(store: StateStore) -> None:
    twin = store.create_twin(make_twin())
    twin.scores.set("financial_confidence", 0.2, "asked about price")
    store.save_twin(twin)
    loaded = store.get_twin("p_001")
    assert loaded.scores.financial_confidence.value == 0.2
    assert loaded.scores.financial_confidence.reason == "asked about price"
    twin.scores.set("emotional_readiness", 1.7, "clamped")
    assert twin.scores.emotional_readiness.value == 1.0


def test_optimistic_locking_rejects_stale_write(store: StateStore) -> None:
    store.create_twin(make_twin())
    copy_a = store.get_twin("p_001")
    copy_b = store.get_twin("p_001")

    copy_a.stage = Stage.educated
    saved_a = store.save_twin(copy_a)
    assert saved_a.updated_at > copy_a.updated_at

    copy_b.stage = Stage.paused
    with pytest.raises(StaleTwinError):
        store.save_twin(copy_b)
    assert store.get_twin("p_001").stage == Stage.educated

    # Saving again from the fresh version works.
    saved_a.stage = Stage.deciding
    store.save_twin(saved_a)
    assert store.get_twin("p_001").stage == Stage.deciding


def test_save_missing_twin(store: StateStore) -> None:
    with pytest.raises(TwinNotFoundError):
        store.save_twin(make_twin("ghost"))


def test_list_due_for_timer(store: StateStore) -> None:
    now = utcnow()
    store.create_twin(make_twin("due", timer_at=now - timedelta(minutes=1)))
    store.create_twin(make_twin("later", timer_at=now + timedelta(hours=1)))
    store.create_twin(make_twin("none"))
    store.create_twin(
        make_twin("escalated", timer_at=now - timedelta(minutes=5), stage=Stage.escalated)
    )
    due = store.list_due_for_timer(now)
    assert [t.patient_id for t in due] == ["due"]


def test_list_twins_by_stage(store: StateStore) -> None:
    store.create_twin(make_twin("a", stage=Stage.deciding))
    store.create_twin(make_twin("b"))
    assert [t.patient_id for t in store.list_twins(stage=Stage.deciding)] == ["a"]
    assert len(store.list_twins(account_id="example")) == 2
