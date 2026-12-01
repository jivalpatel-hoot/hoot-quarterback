"""Read-only audit API at /audit."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response

from audit.auth import require_user
from audit.services import AuditServices, services, timeline
from quarterback.twin import Stage
from tools.state_store import TwinNotFoundError

router = APIRouter(prefix="/audit", tags=["audit"], dependencies=[Depends(require_user)])

CSV_COLUMNS = [
    "decision_id",
    "created_at",
    "patient_id",
    "signal_kind",
    "move",
    "outcome",
    "channel",
    "kind",
    "purpose",
    "agent_provenance",
    "claims_used",
    "approved_by_hooks",
    "hook_results",
    "body",
    "script",
    "video_ref",
    "hoot_message_id",
    "escalation_id",
    "dry_run",
    "error",
]


def patient_row(twin: Any) -> dict[str, Any]:
    return {
        "patient_id": twin.patient_id,
        "account_id": twin.account_id,
        "stage": twin.stage.value,
        "updated_at": twin.updated_at.isoformat(),
        "timer_at": twin.timer_at.isoformat() if twin.timer_at else None,
        "open_escalation": twin.open_escalation.escalation_id if twin.open_escalation else None,
        "predicted_dropoff": twin.predicted_dropoff,
    }


@router.get("/patients")
async def list_patients(
    stage: Stage | None = None,
    account_id: str | None = None,
    limit: int = 500,
    svc: AuditServices = Depends(services),
) -> list[dict[str, Any]]:
    twins = await asyncio.to_thread(svc.store.list_twins, account_id, stage, limit)
    return [patient_row(t) for t in twins]


@router.get("/patients/{patient_id}/timeline")
async def patient_timeline(
    patient_id: str, svc: AuditServices = Depends(services)
) -> dict[str, Any]:
    try:
        twin = await asyncio.to_thread(svc.store.get_twin, patient_id)
    except TwinNotFoundError as exc:
        raise HTTPException(404, "no such patient") from exc
    decisions = await asyncio.to_thread(svc.decisions.for_patient, patient_id)
    return {
        "patient": patient_row(twin),
        "scores": twin.scores.model_dump(mode="json"),
        "consent": twin.consent.model_dump(mode="json"),
        "timeline": timeline(twin, decisions),
    }


@router.get("/escalations")
async def list_escalations(
    account_id: str | None = None,
    include_resolved: bool = False,
    svc: AuditServices = Depends(services),
) -> list[dict[str, Any]]:
    items = await asyncio.to_thread(svc.escalations.list, account_id, not include_resolved)
    return [e.model_dump(mode="json") for e in items]


@router.get("/review")
async def list_review(
    account_id: str | None = None,
    status: str | None = "pending",
    svc: AuditServices = Depends(services),
) -> list[dict[str, Any]]:
    items = await asyncio.to_thread(svc.review_queue.list, status, account_id)
    return [i.model_dump(mode="json") for i in items]


@router.get("/accounts/{account_id}/provenance.csv")
async def provenance_csv(account_id: str, svc: AuditServices = Depends(services)) -> Response:
    """Every decision with its outbound action, for MLR review. Contains PHI."""
    records = await asyncio.to_thread(svc.decisions.for_account, account_id)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", account_id)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    for r in records:
        a = r.action or {}
        writer.writerow(
            {
                "decision_id": r.decision_id,
                "created_at": r.created_at.isoformat(),
                "patient_id": r.patient_id,
                "signal_kind": r.signal_kind,
                "move": r.move,
                "outcome": r.outcome,
                "channel": a.get("channel"),
                "kind": a.get("kind"),
                "purpose": a.get("purpose"),
                "agent_provenance": ";".join(a.get("agent_provenance", [])),
                "claims_used": ";".join(a.get("claims_used", [])),
                "approved_by_hooks": ";".join(a.get("approved_by_hooks", [])),
                "hook_results": json.dumps(
                    [f"{h['hook']}:{h['decision']}" for h in r.hook_results]
                ),
                "body": a.get("body"),
                "script": a.get("script"),
                "video_ref": a.get("video_ref"),
                "hoot_message_id": r.hoot_message_id,
                "escalation_id": r.escalation_id,
                "dry_run": r.dry_run,
                "error": r.error,
            }
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}-provenance.csv"'},
    )
