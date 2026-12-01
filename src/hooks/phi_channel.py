"""phi_channel_hook: HIPAA minimum necessary for SMS and RCS bodies."""

from __future__ import annotations

import re

from hooks.base import Allow, Block, HookContext, HookResult
from quarterback.actions import ProposedAction
from quarterback.twin import Channel, PatientTwin

NAME = "phi_channel_hook"
PLAIN_CHANNELS = {Channel.sms, Channel.rcs}

LAB_VALUE = re.compile(
    r"\b\d+(\.\d+)?\s*(mg/dl|mmol/l|mg|mcg|iu|units?|mmhg|diopters?)\b"
    r"|\b(a1c|hba1c|ldl|hdl|egfr|tsh|psa|inr)\b"
    r"|[-+]\d+\.\d{2}\b",
    re.IGNORECASE,
)


def find_phi(text: str, terms: list[str]) -> list[str]:
    found = [t for t in terms if re.search(rf"\b{re.escape(t)}\b", text, re.IGNORECASE)]
    if LAB_VALUE.search(text):
        found.append("lab or measurement value")
    return found


async def phi_channel_hook(
    twin: PatientTwin, action: ProposedAction, ctx: HookContext
) -> HookResult:
    if action.channel not in PLAIN_CHANNELS or ctx.account.phi_allowed_in_sms:
        return Allow(NAME)
    terms = list(ctx.account.phi_terms)
    if ctx.claims.therapy_name:
        terms.append(ctx.claims.therapy_name)
    found = find_phi(action.body, sorted(set(terms)))
    if found:
        return Block(
            NAME,
            f"{action.channel.value} body contains PHI ({', '.join(sorted(set(found)))}); "
            "move that content behind an authenticated link or into the video",
        )
    return Allow(NAME)
