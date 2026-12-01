"""Minimal HTML dashboard at /audit/ui: patients, timelines, escalations, review queue."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from audit.auth import check_csrf, csrf_token, require_user
from audit.review import ReviewError
from audit.services import AuditServices, services, timeline
from quarterback.twin import Stage
from tools.state_store import TwinNotFoundError

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
ui = APIRouter(prefix="/audit/ui", tags=["dashboard"])


def render(request: Request, name: str, user: str, **context: Any) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        name,
        {"user": user, "csrf": csrf_token(request.app.state.settings, user), **context},
    )


@ui.get("", response_class=HTMLResponse, include_in_schema=False)
async def home() -> RedirectResponse:
    return RedirectResponse("/audit/ui/patients", status_code=303)


@ui.get("/patients", response_class=HTMLResponse)
async def patients(
    request: Request,
    stage: str | None = None,
    account_id: str | None = None,
    user: str = Depends(require_user),
    svc: AuditServices = Depends(services),
) -> HTMLResponse:
    stage_filter = Stage(stage) if stage else None
    twins = await asyncio.to_thread(svc.store.list_twins, account_id or None, stage_filter, 500)
    accounts = sorted({t.account_id for t in twins})
    modes = {a: svc.account_settings.review_mode(a) for a in accounts}
    return render(
        request,
        "patients.html",
        user,
        twins=twins,
        stages=[s.value for s in Stage],
        stage=stage,
        account_id=account_id,
        review_modes=modes,
    )


@ui.get("/patients/{patient_id}", response_class=HTMLResponse)
async def patient(
    request: Request,
    patient_id: str,
    user: str = Depends(require_user),
    svc: AuditServices = Depends(services),
) -> HTMLResponse:
    try:
        twin = await asyncio.to_thread(svc.store.get_twin, patient_id)
    except TwinNotFoundError as exc:
        raise HTTPException(404, "no such patient") from exc
    decisions = await asyncio.to_thread(svc.decisions.for_patient, patient_id)
    return render(request, "timeline.html", user, twin=twin, entries=timeline(twin, decisions))


@ui.get("/escalations", response_class=HTMLResponse)
async def escalations(
    request: Request, user: str = Depends(require_user), svc: AuditServices = Depends(services)
) -> HTMLResponse:
    items = await asyncio.to_thread(svc.escalations.list, None, True)
    return render(request, "escalations.html", user, escalations=items)


@ui.post("/escalations/{escalation_id}/resolve")
async def resolve(
    request: Request,
    escalation_id: str,
    note: str = Form(""),
    csrf: str = Form(""),
    user: str = Depends(require_user),
    svc: AuditServices = Depends(services),
) -> RedirectResponse:
    check_csrf(request.app.state.settings, user, csrf)
    try:
        await svc.review.resolve_escalation(escalation_id, user, note)
    except ReviewError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/audit/ui/escalations", status_code=303)


@ui.get("/review", response_class=HTMLResponse)
async def review(
    request: Request, user: str = Depends(require_user), svc: AuditServices = Depends(services)
) -> HTMLResponse:
    pending = await asyncio.to_thread(svc.review_queue.list, "pending", None)
    recent = [
        i
        for i in await asyncio.to_thread(svc.review_queue.list, None, None)
        if i.status != "pending"
    ][-20:]
    return render(request, "review.html", user, pending=pending, recent=list(reversed(recent)))


@ui.post("/review/{item_id}/approve")
async def approve(
    request: Request,
    item_id: str,
    body: str = Form(...),
    csrf: str = Form(""),
    user: str = Depends(require_user),
    svc: AuditServices = Depends(services),
) -> RedirectResponse:
    check_csrf(request.app.state.settings, user, csrf)
    try:
        await svc.review.approve(item_id, user, edited_body=body)
    except ReviewError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/audit/ui/review", status_code=303)


@ui.post("/review/{item_id}/reject")
async def reject(
    request: Request,
    item_id: str,
    note: str = Form(""),
    csrf: str = Form(""),
    user: str = Depends(require_user),
    svc: AuditServices = Depends(services),
) -> RedirectResponse:
    check_csrf(request.app.state.settings, user, csrf)
    try:
        await svc.review.reject(item_id, user, note)
    except ReviewError as exc:
        raise HTTPException(409, str(exc)) from exc
    return RedirectResponse("/audit/ui/review", status_code=303)


@ui.post("/accounts/{account_id}/review-mode")
async def set_review_mode(
    request: Request,
    account_id: str,
    on: str = Form(...),
    csrf: str = Form(""),
    user: str = Depends(require_user),
    svc: AuditServices = Depends(services),
) -> RedirectResponse:
    check_csrf(request.app.state.settings, user, csrf)
    await asyncio.to_thread(svc.account_settings.set_review_mode, account_id, on == "true", user)
    return RedirectResponse("/audit/ui/patients", status_code=303)
