"""Shared fixtures. Tests never call real Hoot, Synthesia or Anthropic APIs."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import datetime

import pytest
from sqlalchemy import Engine

from quarterback.twin import Channel, Consent, PatientTwin, utcnow
from tools.db import make_engine, metadata
from tools.state_store import StateStore


@pytest.fixture
def engine() -> Iterator[Engine]:
    url = os.environ.get("TEST_DATABASE_URL", "sqlite+pysqlite:///:memory:")
    eng = make_engine(url)
    metadata.drop_all(eng)
    metadata.create_all(eng)
    yield eng
    metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture
def store(engine: Engine) -> StateStore:
    return StateStore(engine)


def make_twin(patient_id: str = "p_001", **overrides: object) -> PatientTwin:
    base: dict[str, object] = {
        "patient_id": patient_id,
        "account_id": "example",
        "journey_id": "j_myopia",
        "first_name": "Maya",
        "doctor_id": "dr_example",
        "approved_content_set_id": "example",
        "channel_preference": Channel.sms,
        "consent": Consent(
            sms_opted_in=True, rcs_opted_in=True, email_opted_in=True, timezone="America/New_York"
        ),
    }
    base.update(overrides)
    return PatientTwin.model_validate(base)


@pytest.fixture
def twin() -> PatientTwin:
    return make_twin()


@pytest.fixture
def now() -> datetime:
    return utcnow()


# Hook and agent fixtures ---------------------------------------------------------------------

from hooks.base import HookContext  # noqa: E402
from quarterback.config import CONTENT_DIR, Settings  # noqa: E402
from quarterback.content import ContentRepo  # noqa: E402
from tests.fakes import ScriptedLLM  # noqa: E402


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        run_worker=False,
        hoot_webhook_secret="test-secret",
        anthropic_api_key="",
        database_url="sqlite+pysqlite:///:memory:",
    )


@pytest.fixture
def content() -> ContentRepo:
    return ContentRepo(CONTENT_DIR)


@pytest.fixture
def llm() -> ScriptedLLM:
    return ScriptedLLM()


def make_ctx(
    settings: Settings, llm: ScriptedLLM, content: ContentRepo, now: datetime, **kw: object
) -> HookContext:
    return HookContext(
        settings=settings,
        llm=llm,
        now=now,
        account=content.account("example"),
        claims=content.claims("example"),
        **kw,  # type: ignore[arg-type]
    )
