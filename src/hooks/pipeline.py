"""The fixed hook order. Nothing reaches a patient without passing run_hooks.

Order matters:
1. hard_stop_hook   safety first: escalation beats everything
2. consent_hook     opt-outs and channel consent; defers past quiet hours
3. send_cap_hook    per-patient weekly cap
4. dash_hook        colons, not dashes, before any text is checked
5. claims_hook      approved claims only; may append required safety info
6. phi_channel_hook checks the final SMS or RCS body, after any safety info was added
7. provenance_hook  always last, never blocks
"""

from __future__ import annotations

from hooks.base import Allow, Block, Hook, HookContext, HookOutcome, Modify, PipelineResult
from hooks.claims import claims_hook
from hooks.consent import consent_hook
from hooks.hard_stop import hard_stop_hook
from hooks.phi_channel import phi_channel_hook
from hooks.provenance import provenance_hook
from hooks.send_cap import send_cap_hook
from hooks.style import dash_hook
from quarterback.actions import ProposedAction
from quarterback.twin import PatientTwin

HOOK_ORDER: list[tuple[str, Hook]] = [
    ("hard_stop_hook", hard_stop_hook),
    ("consent_hook", consent_hook),
    ("send_cap_hook", send_cap_hook),
    ("dash_hook", dash_hook),
    ("claims_hook", claims_hook),
    ("phi_channel_hook", phi_channel_hook),
    ("provenance_hook", provenance_hook),
]


async def run_hooks(
    twin: PatientTwin,
    action: ProposedAction,
    ctx: HookContext,
    hooks: list[tuple[str, Hook]] | None = None,
) -> PipelineResult:
    current = action.model_copy(deep=True, update={"approved_by_hooks": []})
    outcomes: list[HookOutcome] = []
    for name, hook in hooks or HOOK_ORDER:
        result = await hook(twin, current, ctx)
        if isinstance(result, Block):
            outcomes.append(HookOutcome(hook=name, decision="block", reason=result.reason))
            return PipelineResult(
                allowed=False,
                action=current,
                blocked_by=name,
                reason=result.reason,
                escalation=result.escalation,
                outcomes=outcomes,
            )
        if isinstance(result, Modify):
            outcomes.append(HookOutcome(hook=name, decision="modify", reason=result.note))
            current = result.action
            if result.note:
                current.hook_notes.append(f"{name}: {result.note}")
        elif isinstance(result, Allow):
            outcomes.append(HookOutcome(hook=name, decision="allow"))
        if name != "provenance_hook":
            current.approved_by_hooks.append(name)
    return PipelineResult(allowed=True, action=current, outcomes=outcomes)
