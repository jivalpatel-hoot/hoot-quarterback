"""Operator CLI. Run with: uv run python -m quarterback.cli <command> ...

Commands print ids and scripts to the operator's terminal only. Nothing here sends to a patient
unless a command says so explicitly.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from agents.base import AgentDeps, Move
from agents.clinical import ClinicalAgent
from quarterback.brief import Brief
from quarterback.config import get_settings
from quarterback.signals import Signal
from quarterback.twin import Stage
from quarterback.wiring import build_runtime
from tools.db import metadata


async def render_test(patient_id: str) -> int:
    """Run Studio in dry_run for one patient and print the script. No render, no upload."""
    runtime = build_runtime(get_settings(), dry_run=True)
    twin = runtime.store.get_twin(patient_id)
    clinical = ClinicalAgent(AgentDeps(runtime.settings, runtime.llm, runtime.content))
    base = clinical.baseline(twin, "What should the next video cover?", None)
    brief = Brief(
        move=Move.send,
        what_to_say=base.address,
        clinical_brief=base.clinical_brief,
        claim_context=base.claim_context or "education",
        channel=twin.channel_preference,
        audience=twin.decision_maker,
        language=twin.language,
        reading_level=twin.reading_level,
        video_needed=True,
        patient_specific=True,
        provenance=["clinical"],
    )
    video = await runtime.studio.produce(brief, twin, dry_run=True)
    print(f"patient: {patient_id}")
    print(f"claims used: {', '.join(video.claims_used) or 'none'}")
    print(f"estimated length: {video.render_cost_estimate.minutes} min")
    print("\n--- script ---\n")
    print(video.script)
    return 0


def review_mode(account_id: str, state: str | None, by: str) -> int:
    runtime = build_runtime(get_settings())
    store = runtime.audit.account_settings
    if state is not None:
        store.set_review_mode(account_id, state == "on", by)
    print(f"review mode for {account_id}: {'on' if store.review_mode(account_id) else 'off'}")
    return 0


async def replay(patient_id: str) -> int:
    """Replay a patient's recorded signals through a fresh dry_run orchestrator.

    Uses a scratch in-memory database, so production twins and logs are untouched, and dry_run,
    so nothing reaches Hoot. Model calls are live (needs ANTHROPIC_API_KEY); results can differ
    from the original run.
    """
    settings = get_settings()
    source = build_runtime(settings)
    recorded = [d for d in source.decisions.for_patient(patient_id) if d.signal]
    if not recorded:
        print(f"no recorded signals for {patient_id}")
        return 1
    scratch_settings = settings.model_copy(update={"database_url": "sqlite+pysqlite:///:memory:"})
    scratch = build_runtime(scratch_settings, dry_run=True)
    metadata.create_all(scratch.engine)
    first = recorded[0]
    if first.signal_kind != "enrollment":
        twin = source.store.get_twin(patient_id)
        seed = twin.model_copy(
            update={"history": [], "open_escalation": None, "stage": Stage.enrolled}
        )
        scratch.store.create_twin(seed)
    print(f"replaying {len(recorded)} signals for {patient_id} in dry_run\n")
    for original in recorded:
        signal = Signal.model_validate(original.signal)
        scratch.orchestrator.d.clock = lambda s=signal: s.received_at
        result = await scratch.orchestrator.handle(signal)
        new = f"{result.move}/{result.outcome}" if result else "ignored"
        print(
            f"{signal.received_at:%Y-%m-%d %H:%M} {signal.kind.value:<16} "
            f"was {original.move}/{original.outcome:<16} now {new}"
        )
    return 0


async def prerender(patient_id: str) -> int:
    """Pre-render the common-moment variants for this patient's doctor and language."""
    runtime = build_runtime(get_settings())
    twin = runtime.store.get_twin(patient_id)
    out = await runtime.studio.prerender_variants(twin)
    for moment, video in out.items():
        print(f"{moment}: {video.video_ref} ({'cached' if video.cached else 'rendered'})")
    return 0


async def resolve(escalation_id: str, by: str, note: str) -> int:
    runtime = build_runtime(get_settings())
    twin = await runtime.audit.review.resolve_escalation(escalation_id, by, note)
    print(f"resolved {escalation_id}; {twin.patient_id} resumes at stage {twin.stage.value}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="quarterback")
    sub = parser.add_subparsers(dest="command", required=True)
    rt = sub.add_parser("render-test", help="write a Studio script in dry_run and print it")
    rt.add_argument("--patient-id", required=True)
    rm = sub.add_parser("review-mode", help="show or set review mode for an account")
    rm.add_argument("--account-id", required=True)
    rm.add_argument("--set", choices=["on", "off"])
    rm.add_argument("--by", default="cli")
    rp = sub.add_parser("replay", help="replay a patient's signals in dry_run")
    rp.add_argument("--patient-id", required=True)
    pr = sub.add_parser("prerender", help="pre-render common-moment variants for a doctor")
    pr.add_argument("--patient-id", required=True, help="any patient of that doctor")
    rs = sub.add_parser("resolve", help="resolve an escalation and resume the journey")
    rs.add_argument("--escalation-id", required=True)
    rs.add_argument("--by", required=True)
    rs.add_argument("--note", default="")
    args = parser.parse_args(argv)
    if args.command == "render-test":
        return asyncio.run(render_test(args.patient_id))
    if args.command == "review-mode":
        return review_mode(args.account_id, args.set, args.by)
    if args.command == "replay":
        return asyncio.run(replay(args.patient_id))
    if args.command == "prerender":
        return asyncio.run(prerender(args.patient_id))
    if args.command == "resolve":
        return asyncio.run(resolve(args.escalation_id, args.by, args.note))
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
