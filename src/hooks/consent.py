"""consent_hook: opt-outs, channel consent, quiet hours."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from hooks.base import Allow, Block, HookContext, HookResult, Modify
from quarterback.actions import ProposedAction
from quarterback.twin import Consent, PatientTwin

NAME = "consent_hook"


def in_quiet_hours(consent: Consent, at: datetime) -> bool:
    local = at.astimezone(ZoneInfo(consent.timezone))
    start, end, hour = consent.quiet_hours_start, consent.quiet_hours_end, local.hour
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def next_allowed_time(consent: Consent, at: datetime) -> datetime:
    """The first moment at or after `at` that is outside quiet hours."""
    if not in_quiet_hours(consent, at):
        return at
    tz = ZoneInfo(consent.timezone)
    local = at.astimezone(tz)
    candidate = datetime.combine(local.date(), time(consent.quiet_hours_end), tzinfo=tz)
    if candidate <= local:
        candidate += timedelta(days=1)
    return candidate.astimezone(at.tzinfo)


def channel_problem(twin: PatientTwin, action: ProposedAction) -> str | None:
    consent = twin.consent
    if consent.opted_out_at is not None:
        return "patient opted out"
    if not consent.channel_opted_in(action.channel):
        return f"patient not opted in to {action.channel.value}"
    return None


async def consent_hook(twin: PatientTwin, action: ProposedAction, ctx: HookContext) -> HookResult:
    problem = channel_problem(twin, action)
    if problem:
        return Block(NAME, problem)

    if action.purpose in ("reply", "holding") and ctx.account.allow_replies_in_quiet_hours:
        return Allow(NAME)

    send_at = action.send_at or ctx.now
    if in_quiet_hours(twin.consent, send_at):
        new_time = next_allowed_time(twin.consent, send_at)
        return Modify(
            NAME,
            action.model_copy(update={"send_at": new_time}),
            note="deferred past quiet hours",
        )
    return Allow(NAME)
