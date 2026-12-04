"""Doctor view (T12): the signed-in doctor's own clinic queue, one patient at a time.

The clinic comes from the doctor's account (app_metadata.clinic). The next patient's card, then
"Call in" -> "Seen" (both audited); Seen brings up the next patient. Call in marks the HIS
appointment arrived and Seen marks it completed, through the HIS adapter (CLAUDE.md §4); a HIS
failure never undoes the doctor's step. Feedback is the T10b endpoint
(POST /api/doctor/sessions/{id}/feedback, app/routers/learning.py). Role: doctor.
"""

from __future__ import annotations

import contextlib
from datetime import date
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.service import IntakeService
from app.auth.roles import Actor, require_roles
from app.his_adapter.client import HisError, Status
from app.learning.queue import DOCTOR_REASONS, LearningError
from app.questions.bank import load_bank
from app.staff import console

router = APIRouter(prefix="/api/doctor", tags=["doctor"])
Doctor = Annotated[Actor, Depends(require_roles("doctor"))]
NAMES: dict[str, str] = dict(load_bank().targets)
NO_CLINIC = "Your account has no clinic set. Please ask an admin to set it."


def _engine(request: Request) -> AsyncEngine:
    return cast(AsyncEngine, request.app.state.engine)


def _clinic(actor: Actor) -> str:
    if actor.clinic not in NAMES:
        raise HTTPException(403, NO_CLINIC)
    return str(actor.clinic)


@router.get("/next")
async def next_patient(
    request: Request,
    actor: Doctor,
    day: Annotated[date | None, Query(alias="date")] = None,
) -> dict[str, Any]:
    """This doctor's clinic only: the patient called in, or the next one waiting, plus what the
    feedback form needs (the clinics and the thumbs-down reasons)."""
    clinic = _clinic(actor)
    async with _engine(request).connect() as conn:
        result = await console.doctor_next(conn, NAMES, day or console.ist_today(), clinic)
    result["targets"] = [{"code": c, "name": n} for c, n in NAMES.items()]
    result["reasons"] = [{"code": c, "text": t} for c, t in DOCTOR_REASONS.items()]
    return result


async def _his_status(request: Request, step: dict[str, Any], frm: str, to: Status) -> None:
    """Move the HIS appointment along (booked -> arrived, arrived -> completed) if it is there."""
    service = cast(IntakeService | None, request.app.state.intake)
    if service is None or not step.get("appointment_id") or step.get("appointment_status") != frm:
        return
    with contextlib.suppress(HisError):
        async with service.deps.his() as his:
            await his.update_appointment(str(step["appointment_id"]), to)


@router.post("/sessions/{session_id}/call-in")
async def call_in(request: Request, session_id: UUID, actor: Doctor) -> dict[str, Any]:
    _clinic(actor)
    try:
        async with _engine(request).begin() as conn:
            step = await console.call_in(conn, session_id, actor)
    except LearningError as exc:
        raise HTTPException(exc.status, exc.message) from exc
    await _his_status(request, step, "booked", "arrived")
    return step


@router.post("/sessions/{session_id}/seen")
async def seen(request: Request, session_id: UUID, actor: Doctor) -> dict[str, Any]:
    _clinic(actor)
    try:
        async with _engine(request).begin() as conn:
            step = await console.mark_seen(conn, session_id, actor)
    except LearningError as exc:
        raise HTTPException(exc.status, exc.message) from exc
    await _his_status(request, step, "arrived", "fulfilled")
    return step
