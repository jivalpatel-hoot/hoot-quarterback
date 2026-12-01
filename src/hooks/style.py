"""dash_hook: no em or en dashes in patient-facing text; colons instead."""

from __future__ import annotations

import re

from hooks.base import Allow, HookContext, HookResult, Modify
from quarterback.actions import ProposedAction
from quarterback.twin import PatientTwin

NAME = "dash_hook"
EN_DASH, EM_DASH = chr(0x2013), chr(0x2014)
DASHES = re.compile(rf"\s*[{EN_DASH}{EM_DASH}]\s*")


def replace_dashes(text: str) -> str:
    return DASHES.sub(": ", text)


async def dash_hook(twin: PatientTwin, action: ProposedAction, ctx: HookContext) -> HookResult:
    body = replace_dashes(action.body)
    script = replace_dashes(action.script) if action.script else action.script
    if body == action.body and script == action.script:
        return Allow(NAME)
    return Modify(
        NAME, action.model_copy(update={"body": body, "script": script}), "dashes to colons"
    )
