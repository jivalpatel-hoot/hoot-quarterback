"""Consent (always on): wraps consent_hook logic so it can recommend channel changes."""

from __future__ import annotations

from agents.base import Agent, Recommendation
from hooks.consent import in_quiet_hours, next_allowed_time
from quarterback.signals import Signal
from quarterback.twin import Channel, PatientTwin

CHANNEL_ORDER = [Channel.rcs, Channel.sms, Channel.email]


class ConsentAgent(Agent):
    name = "consent"

    async def advise(
        self, twin: PatientTwin, question: str, signal: Signal | None = None
    ) -> Recommendation:
        c = twin.consent
        if c.opted_out_at is not None:
            return Recommendation(
                agent=self.name, veto=True, veto_reason="patient opted out", confidence=1.0
            )
        preferred = twin.channel_preference
        allowed = [ch for ch in [preferred, *CHANNEL_ORDER] if c.channel_opted_in(ch)]
        if not allowed:
            return Recommendation(
                agent=self.name,
                veto=True,
                veto_reason="no channel with consent",
                flags=["no_consented_channel"],
                confidence=1.0,
            )
        channel = allowed[0]
        rec = Recommendation(agent=self.name, channel=channel, confidence=1.0)
        if channel != preferred:
            rec.address = f"Use {channel.value}: no consent on {preferred.value}."
        now = self.deps.now()
        if in_quiet_hours(c, now):
            rec.address = (rec.address + " " if rec.address else "") + (
                f"Quiet hours now; earliest send {next_allowed_time(c, now).isoformat()}."
            )
        return rec
