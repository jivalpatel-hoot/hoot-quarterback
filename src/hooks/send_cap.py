"""send_cap_hook: limit outbound touches per rolling 7 days."""

from __future__ import annotations

from datetime import timedelta

from hooks.base import Allow, Block, HookContext, HookResult
from quarterback.actions import ProposedAction
from quarterback.twin import Direction, PatientTwin, TouchKind

NAME = "send_cap_hook"
COUNTED_KINDS = {TouchKind.video, TouchKind.text}


def outbound_count(twin: PatientTwin, since_days: int, now_ts: float) -> int:
    window_start = now_ts - timedelta(days=since_days).total_seconds()
    return sum(
        1
        for t in twin.history
        if t.direction == Direction.outbound
        and t.kind in COUNTED_KINDS
        and t.timestamp.timestamp() >= window_start
    )


async def send_cap_hook(twin: PatientTwin, action: ProposedAction, ctx: HookContext) -> HookResult:
    """Block once the patient already has N outbound touches in the last 7 days.

    Blocking at N (not N+1) means the patient never receives more than N. Holding messages
    sent in response to an escalation are not capped.
    """
    if action.purpose == "holding":
        return Allow(NAME)
    cap = ctx.account.send_cap_per_week or ctx.settings.send_cap_per_week
    count = outbound_count(twin, 7, ctx.now.timestamp())
    if count >= cap:
        return Block(NAME, f"send cap reached: {count} outbound touches in 7 days (cap {cap})")
    return Allow(NAME)
