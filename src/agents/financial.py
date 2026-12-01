"""Financial and access: is cost the objection, and what to say about it."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel

from agents.base import AgentDeps, LLMAgent, Recommendation, Urgency
from agents.registry import COST_WORDS
from quarterback.signals import Signal
from quarterback.twin import PatientTwin


class BenefitsResult(BaseModel):
    out_of_pocket_monthly: float | None = None
    coverage_status: str = "unknown"
    prior_auth_required: bool | None = None


class BenefitsLookup(Protocol):
    """Real-time eligibility and benefits. Not built yet (later phase)."""

    async def lookup(self, twin: PatientTwin) -> BenefitsResult | None: ...


class NoBenefitsLookup:
    async def lookup(self, twin: PatientTwin) -> BenefitsResult | None:
        return None


class FinancialAgent(LLMAgent):
    name = "financial"
    dimension = "financial_confidence"

    def __init__(self, deps: AgentDeps, benefits: BenefitsLookup | None = None) -> None:
        super().__init__(deps)
        self.benefits = benefits or NoBenefitsLookup()

    def baseline(self, twin: PatientTwin, question: str, signal: Signal | None) -> Recommendation:
        account = self.deps.content.account(twin.account_id)
        inbound = twin.unanswered_inbound()
        cost_raised = bool(inbound and inbound.text and COST_WORDS.search(inbound.text))
        programs = [p.name for p in account.copay_programs] + [
            f.name for f in account.financing_options
        ]
        if cost_raised:
            return Recommendation(
                agent=self.name,
                address=(
                    "Answer the cost question with the real monthly number from "
                    + (" or ".join(programs) if programs else "the practice's options")
                    + "."
                ),
                urgency=Urgency.high,
                framing="lead with the monthly number, then the value",
                flags=["cost_objection"],
                claim_context="cost",
                score=max(0.0, twin.scores.financial_confidence.value - 0.25),
                score_reason="patient raised cost",
            )
        return Recommendation(
            agent=self.name,
            address="No cost message needed right now.",
            urgency=Urgency.low,
            score=twin.scores.financial_confidence.value,
            score_reason="cost not raised",
        )

    def extra_context(self, twin: PatientTwin, signal: Signal | None) -> str:
        account = self.deps.content.account(twin.account_id)
        lines = ["ACCOUNT PROGRAMS"]
        lines += [f"- {p.name}: {p.summary}" for p in account.copay_programs]
        lines += [f"- {f.name}: {f.summary}" for f in account.financing_options]
        lines.append("BENEFITS: no live lookup available")
        return "\n".join(lines)

    def guard(self, rec: Recommendation, base: Recommendation) -> Recommendation:
        if base.urgency == Urgency.high:
            rec.urgency = Urgency.high
            rec.claim_context = "cost"
            rec.flags = sorted({*rec.flags, "cost_objection"})
        return rec
