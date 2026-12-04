"""Doctor view (T12): the next patient's card. Feedback is the T10b endpoint
(POST /api/doctor/sessions/{id}/feedback, app/routers/learning.py). Role: doctor."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.roles import Actor, require_roles
from app.learning.queue import DOCTOR_REASONS
from app.questions.bank import load_bank
from app.staff import console

router = APIRouter(prefix="/api/doctor", tags=["doctor"])
Doctor = Annotated[Actor, Depends(require_roles("doctor"))]
NAMES: dict[str, str] = dict(load_bank().targets)


@router.get("/next")
async def next_patient(
    request: Request,
    _actor: Doctor,
    target: Annotated[str | None, Query()] = None,
    day: Annotated[date | None, Query(alias="date")] = None,
) -> dict[str, Any]:
    """The next patient today without doctor feedback yet (optionally for one clinic), plus
    what the feedback form needs: the clinics and the thumbs-down reasons."""
    if target is not None and target not in NAMES:
        raise HTTPException(422, "Unknown clinic.")
    engine = cast(AsyncEngine, request.app.state.engine)
    async with engine.connect() as conn:
        result = await console.doctor_next(conn, NAMES, day or console.ist_today(), target)
    result["targets"] = [{"code": c, "name": n} for c, n in NAMES.items()]
    result["reasons"] = [{"code": c, "text": t} for c, t in DOCTOR_REASONS.items()]
    return result
