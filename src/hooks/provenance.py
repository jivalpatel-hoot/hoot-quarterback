"""provenance_hook: always last, never blocks. Stamps provenance and records the touch."""

from __future__ import annotations

from datetime import datetime, timedelta

from hooks.base import HookContext, HookResult, Modify
from quarterback.actions import ProposedAction
from quarterback.twin import Direction, PatientTwin, TouchKind, TouchRecord

NAME = "provenance_hook"


def touch_for(action: ProposedAction, at: datetime) -> TouchRecord:
    return TouchRecord(
        timestamp=action.send_at or at,
        direction=Direction.outbound,
        channel=action.channel,
        kind=TouchKind.video if action.video_ref or action.kind == "video" else TouchKind.text,
        content_ref=action.video_ref or action.action_id,
        text=action.body,
        agent_provenance=list(action.agent_provenance),
        claims_used=list(action.claims_used),
        approved_by_hooks=list(action.approved_by_hooks),
    )


async def provenance_hook(
    twin: PatientTwin, action: ProposedAction, ctx: HookContext
) -> HookResult:
    stamped = action.model_copy(update={"approved_by_hooks": [*action.approved_by_hooks, NAME]})
    deferred = stamped.send_at is not None and stamped.send_at > ctx.now + timedelta(minutes=1)
    if ctx.record and not deferred:
        # A deferred send is recorded when it actually goes out, after the hooks run again.
        twin.history.append(touch_for(stamped, ctx.now))
    return Modify(NAME, stamped, "provenance recorded")
