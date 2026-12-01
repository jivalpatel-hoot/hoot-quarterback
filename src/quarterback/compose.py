"""Composers turn a Brief into a ProposedAction. The router picks one per wake."""

from __future__ import annotations

from typing import Protocol

from quarterback.actions import ProposedAction
from quarterback.brief import Brief
from quarterback.signals import Signal, SignalKind
from quarterback.twin import PatientTwin


class Composer(Protocol):
    async def compose(
        self, brief: Brief, twin: PatientTwin, signal: Signal, feedback: str | None = None
    ) -> ProposedAction: ...


class ComposerRouter:
    """Replies go to the conversation composer, video briefs to Studio, the rest to text."""

    def __init__(
        self, text: Composer, video: Composer | None = None, reply: Composer | None = None
    ) -> None:
        self.text = text
        self.video = video
        self.reply = reply

    def pick(self, brief: Brief, signal: Signal) -> Composer:
        if brief.video_needed and self.video is not None:
            return self.video
        if signal.kind == SignalKind.reply and self.reply is not None:
            return self.reply
        return self.text

    async def compose(
        self, brief: Brief, twin: PatientTwin, signal: Signal, feedback: str | None = None
    ) -> ProposedAction:
        return await self.pick(brief, signal).compose(brief, twin, signal, feedback)
