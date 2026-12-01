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
from quarterback.wiring import build_runtime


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="quarterback")
    sub = parser.add_subparsers(dest="command", required=True)
    rt = sub.add_parser("render-test", help="write a Studio script in dry_run and print it")
    rt.add_argument("--patient-id", required=True)
    args = parser.parse_args(argv)
    if args.command == "render-test":
        return asyncio.run(render_test(args.patient_id))
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
