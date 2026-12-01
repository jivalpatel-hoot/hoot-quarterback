"""The per-patient quarterback session and the predict step.

Each enrolled patient has one long-running Claude Agent SDK session. Its id is stored on the
twin and resumed on every wake, so the session accumulates context across wakes. On each wake
the session is asked to update the predicted drop-off for the next three journey steps.

The session runs with no tools: it reasons only. Telemetry and non-essential traffic from the
Agent SDK's CLI are disabled so PHI goes to Anthropic and nowhere else.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, Field

from quarterback.config import Settings
from quarterback.signals import Signal
from quarterback.twin import PatientTwin, Stage

log = logging.getLogger(__name__)

NEXT_STEPS: dict[Stage, list[str]] = {
    Stage.enrolled: ["watch_intro", "treatment_decision", "first_dose"],
    Stage.educated: ["treatment_decision", "first_dose", "first_month"],
    Stage.deciding: ["treatment_decision", "first_dose", "first_month"],
    Stage.started: ["first_dose", "first_month", "first_refill"],
    Stage.onboarding: ["first_month", "first_refill", "six_month_visit"],
    Stage.maintaining: ["next_refill", "six_month_visit", "annual_visit"],
    Stage.paused: ["resume_journey", "treatment_decision", "first_dose"],
    Stage.escalated: ["human_handoff_resolved", "resume_journey", "treatment_decision"],
    Stage.completed: [],
}


class Prediction(BaseModel):
    predicted_dropoff: dict[str, float] = Field(
        description="Probability (0 to 1) the patient drops off at each of the next three steps"
    )
    summary: str = Field(default="", description="One sentence on what drives the risk")


class PredictResult(BaseModel):
    prediction: Prediction
    session_id: str | None = None
    source: str = "heuristic"


class Predictor(Protocol):
    async def predict(self, twin: PatientTwin, signal: Signal) -> PredictResult: ...


def heuristic_prediction(twin: PatientTwin) -> Prediction:
    s = twin.scores
    readiness = (
        s.clinical_understanding.value
        + s.emotional_readiness.value
        + s.financial_confidence.value
        + s.behavioral_fit.value
    ) / 4
    base = min(0.95, max(0.02, 1.0 - readiness))
    steps = NEXT_STEPS.get(twin.stage, [])
    return Prediction(
        predicted_dropoff={
            step: round(min(0.95, base * (1 + 0.15 * i)), 3) for i, step in enumerate(steps)
        },
        summary="heuristic from average readiness scores",
    )


class HeuristicPredictor:
    async def predict(self, twin: PatientTwin, signal: Signal) -> PredictResult:
        return PredictResult(
            prediction=heuristic_prediction(twin), session_id=twin.agent_session_id
        )


SYSTEM_PROMPT = """You are the quarterback for one patient's treatment journey. You run beside
the Hoot patient engagement platform. On every wake you receive the patient's current state (the
"twin") and the signal that woke you. You remember earlier wakes in this conversation.

Your task on each wake: estimate the probability (0 to 1) that this patient drops off at each of
the next three journey steps you are given, using the twin's scores, stage, and the last touches.
Drop-off means the patient stops progressing at that step. Be calibrated: most engaged patients
are below 0.3; silence, early video abandonment, unresolved cost questions and caregiver
disagreement raise risk. Return only the structured output."""


def twin_summary(twin: PatientTwin, signal: Signal) -> dict[str, Any]:
    """Minimum necessary context for prediction. Excludes name and message bodies."""
    return {
        "stage": twin.stage.value,
        "language": twin.language,
        "decision_maker": twin.decision_maker.value,
        "scores": twin.scores.values(),
        "next_steps": NEXT_STEPS.get(twin.stage, []),
        "last_touches": [
            {
                "at": t.timestamp.isoformat(),
                "direction": t.direction.value,
                "kind": t.kind.value,
                "channel": t.channel.value if t.channel else None,
                "watch_pct": t.watch_pct,
                "is_question": t.kind.value == "question",
            }
            for t in twin.last_touches(5)
        ],
        "signal": {"kind": signal.kind.value, "received_at": signal.received_at.isoformat()},
        "previous_prediction": twin.predicted_dropoff,
    }


class AgentSdkPredictor:
    """Predict step on the patient's persistent Agent SDK session."""

    def __init__(self, settings: Settings, sessions_dir: Path | None = None) -> None:
        self.settings = settings
        self.sessions_dir = sessions_dir or Path(".agent_sessions")

    async def predict(self, twin: PatientTwin, signal: Signal) -> PredictResult:
        from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        env = {
            "DISABLE_TELEMETRY": "1",
            "DISABLE_ERROR_REPORTING": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        }
        if self.settings.anthropic_api_key:
            env["ANTHROPIC_API_KEY"] = self.settings.anthropic_api_key
        options = ClaudeAgentOptions(
            system_prompt=SYSTEM_PROMPT,
            tools=[],
            setting_sources=[],
            model=self.settings.model,
            resume=twin.agent_session_id,
            max_turns=2,
            cwd=str(self.sessions_dir),
            env=env,
            output_format={"type": "json_schema", "schema": Prediction.model_json_schema()},
        )
        prompt = "Wake. Current state:\n" + json.dumps(twin_summary(twin, signal), indent=2)
        result: ResultMessage | None = None
        async for message in query(prompt=prompt, options=options):
            if isinstance(message, ResultMessage):
                result = message
        if result is None or result.is_error or result.structured_output is None:
            raise RuntimeError("quarterback session returned no prediction")
        prediction = Prediction.model_validate(result.structured_output)
        return PredictResult(
            prediction=prediction, session_id=result.session_id, source="agent_sdk"
        )


class FallbackPredictor:
    """Use the Agent SDK session, falling back to the heuristic if it fails."""

    def __init__(self, primary: Predictor, fallback: Predictor | None = None) -> None:
        self.primary = primary
        self.fallback = fallback or HeuristicPredictor()

    async def predict(self, twin: PatientTwin, signal: Signal) -> PredictResult:
        try:
            return await self.primary.predict(twin, signal)
        except Exception as exc:
            log.warning(
                "predict failed; using heuristic",
                extra={"patient_id": twin.patient_id, "error_type": type(exc).__name__},
            )
            return await self.fallback.predict(twin, signal)
