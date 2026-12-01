"""claims_hook: every factual statement must map to an approved claim.

Claude extracts each factual statement and maps it to claim ids. The mapping is then checked in
code: the ids must exist, each claim must be allowed in this action's context, and each claim's
required safety information must be present (it is appended if missing). Any unsupported
statement blocks the action. If the check cannot run, the action is blocked (fail closed).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from hooks.base import Allow, Block, HookContext, HookResult, Modify
from quarterback.actions import ProposedAction
from quarterback.content import ClaimLibrary
from quarterback.twin import PatientTwin
from tools.llm import LLMError

NAME = "claims_hook"

SYSTEM = """You are a strict medical-legal-regulatory (MLR) reviewer for patient communications.

You receive an approved claim library and a proposed patient message. Your job is to find every
factual statement in the message and map it to the approved claims that support it.

Rules:
- A factual statement is any assertion about the condition, the treatment, how it works,
  results, side effects, safety, dosing, schedule, cost, coverage, programs or visits.
- Greetings, the patient's name, scheduling courtesies, questions to the patient, and calls to
  action that make no factual assertion are not factual statements. Do not list them.
- A statement is supported only if an approved claim states the same fact. Paraphrase is fine
  if the meaning, numbers and qualifiers are unchanged. Anything stronger, broader, more
  certain, more specific, or comparative beyond the claim is NOT supported.
- Never use outside medical knowledge to support a statement. If it is not in the library it is
  unsupported, even if it is true.
- When unsure, mark the statement unsupported.

Return every factual statement you find, each with supported true or false, the claim ids that
support it (empty if unsupported) and a short reason."""


class StatementCheck(BaseModel):
    statement: str
    supported: bool
    claim_ids: list[str] = Field(default_factory=list)
    reason: str = ""


class ClaimsCheck(BaseModel):
    statements: list[StatementCheck]


class ClaimsVerdict(BaseModel):
    unsupported: list[str]
    claims_used: list[str]
    missing_safety_info: list[str]


def build_user_prompt(library: ClaimLibrary, text: str, context: str) -> str:
    return (
        f"APPROVED CLAIM LIBRARY (version {library.version})\n{library.as_prompt_block()}\n\n"
        f"MESSAGE CONTEXT: {context}\n\n"
        f"PROPOSED PATIENT MESSAGE\n<<<\n{text}\n>>>"
    )


def _normalize(s: str) -> str:
    return " ".join(s.lower().split())


async def check_claims(
    library: ClaimLibrary, text: str, context: str, ctx: HookContext
) -> ClaimsVerdict:
    """Run the claims check. Raises LLMError if the model call fails."""
    result = await ctx.llm.structured(
        system=SYSTEM,
        user=build_user_prompt(library, text, context),
        output=ClaimsCheck,
        model=ctx.settings.safety_model,
        effort="medium",
    )
    unsupported: list[str] = []
    used: list[str] = []
    for st in result.statements:
        valid = [cid for cid in st.claim_ids if library.get(cid) is not None]
        if not st.supported or not valid:
            unsupported.append(st.statement)
            continue
        out_of_context = [cid for cid in valid if not library.get(cid).allowed_in(context)]  # type: ignore[union-attr]
        if out_of_context:
            unsupported.append(f"{st.statement} (claim not approved for {context})")
            continue
        used.extend(cid for cid in valid if cid not in used)

    norm_text = _normalize(text)
    missing = []
    for cid in used:
        info = library.get(cid).required_safety_info  # type: ignore[union-attr]
        if info and _normalize(info) not in norm_text and info not in missing:
            missing.append(info)
    return ClaimsVerdict(unsupported=unsupported, claims_used=used, missing_safety_info=missing)


async def claims_hook(twin: PatientTwin, action: ProposedAction, ctx: HookContext) -> HookResult:
    if action.purpose == "holding" and action.body.strip() == ctx.account.safe_holding_message:
        return Allow(NAME)
    try:
        verdict = await check_claims(ctx.claims, action.patient_text(), action.claim_context, ctx)
    except LLMError as exc:
        return Block(NAME, f"claims check unavailable ({exc}); not sending unchecked content")

    if verdict.unsupported:
        listed = "; ".join(verdict.unsupported)
        return Block(NAME, f"unsupported statements: {listed}")

    updates: dict[str, object] = {"claims_used": verdict.claims_used}
    if verdict.missing_safety_info:
        safety = " ".join(verdict.missing_safety_info)
        updates["body"] = f"{action.body.rstrip()} {safety}"
        if action.script:
            updates["script"] = f"{action.script.rstrip()} {safety}"
    note = "safety info appended" if verdict.missing_safety_info else "claims verified"
    return Modify(NAME, action.model_copy(update=updates), note)
