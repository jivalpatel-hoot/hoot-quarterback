"""Shared patient context given to specialist agents. Goes to Anthropic only; never logged."""

from __future__ import annotations

from quarterback.signals import Signal
from quarterback.twin import PatientTwin


def twin_context(twin: PatientTwin, signal: Signal | None, touches: int = 8) -> str:
    lines = [
        "PATIENT",
        f"stage: {twin.stage.value}",
        f"decision maker: {twin.decision_maker.value}",
        f"language: {twin.language}; reading level: grade {twin.reading_level}",
        f"channel preference: {twin.channel_preference.value}",
        "scores: " + ", ".join(f"{k}={v:.2f}" for k, v in twin.scores.values().items()),
        "predicted drop-off: "
        + (", ".join(f"{k}={v:.2f}" for k, v in twin.predicted_dropoff.items()) or "none yet"),
        "",
        "RECENT TOUCHES (oldest first)",
    ]
    for t in twin.last_touches(touches):
        bits = [t.timestamp.strftime("%Y-%m-%d %H:%M"), t.direction.value, t.kind.value]
        if t.channel:
            bits.append(t.channel.value)
        if t.watch_pct is not None:
            bits.append(f"watched {t.watch_pct:.0f}%")
        if t.text:
            bits.append(f'text: "{t.text}"')
        lines.append(" | ".join(bits))
    if signal is not None:
        lines += ["", f"WAKING SIGNAL: {signal.kind.value}"]
    return "\n".join(lines)
