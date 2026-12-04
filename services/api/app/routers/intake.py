"""Kiosk intake endpoints (CLAUDE.md §6). After check-in, calls carry X-Session-Token."""

from __future__ import annotations

from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Body, Header, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.questionnaire import follow_up_target
from app.agent.schemas import (
    FRONT_DESK_MESSAGE,
    AnswerRequest,
    CheckInRequest,
    CheckInResponse,
    ComplaintRequest,
    ConsentRequest,
    ConsentResponse,
    KioskStep,
)
from app.agent.service import IntakeService, KioskError
from app.his_adapter.client import HisError
from app.staff.kiosks import KIOSK_ID

router = APIRouter(prefix="/api/intake", tags=["intake"])
Token = Annotated[str | None, Header(alias="X-Session-Token")]


def _service(request: Request) -> IntakeService:
    service = cast(IntakeService | None, getattr(request.app.state, "intake", None))
    if service is None:
        raise KioskError(503, FRONT_DESK_MESSAGE)
    return service


@router.post("/sessions", status_code=201)
async def check_in(
    request: Request,
    body: Annotated[CheckInRequest, Body()],
    kiosk_id: Annotated[str | None, Header(alias="X-Kiosk-Id", max_length=32)] = None,
) -> CheckInResponse:
    """Check in. X-Kiosk-Id (optional) says which kiosk, so staff know where to go if an
    emergency alert fires; an id that is not in the expected form is ignored."""
    response = await _service(request).check_in(body)
    kiosk = (kiosk_id or "").strip().lower()
    if KIOSK_ID.match(kiosk):
        engine = cast(AsyncEngine, request.app.state.engine)
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE app.intake_sessions SET kiosk_id = :k WHERE id = :s"),
                {"k": kiosk, "s": response.session_id},
            )
    return response


@router.post("/sessions/{session_id}/consent")
async def consent(
    request: Request, session_id: UUID, body: ConsentRequest, token: Token = None
) -> ConsentResponse:
    return await _service(request).consent(session_id, token, body)


@router.post("/sessions/{session_id}/complaint")
async def complaint(
    request: Request, session_id: UUID, body: ComplaintRequest, token: Token = None
) -> KioskStep:
    return await _service(request).complaint(session_id, token, body)


@router.post("/sessions/{session_id}/answer")
async def answer(
    request: Request, session_id: UUID, body: AnswerRequest, token: Token = None
) -> KioskStep:
    return await _service(request).answer(session_id, token, body)


@router.post("/sessions/{session_id}/confirm")
async def confirm(request: Request, session_id: UUID, token: Token = None) -> KioskStep:
    return await _service(request).confirm(session_id, token)


@router.get("/sessions/{session_id}/follow-up")
async def follow_up_details(
    request: Request, session_id: UUID, token: Token = None
) -> dict[str, str | None]:
    """For the kiosk's confirm step after "Yes, it's a follow-up" (T12): the clinic and the
    doctor of the visit being followed up. No clinical content; the patient's own session only.
    The booking itself still takes the first free slot in that clinic."""
    service = _service(request)
    row = await service._session(session_id, token)  # checks the kiosk session token
    if row["status"] != "started":
        raise KioskError(409, "This session is past the follow-up question.")
    try:
        async with service.deps.his() as his:
            visits = await his.get_visit_history(str(row["patient_ref"]))
    except HisError as exc:
        raise KioskError(503, FRONT_DESK_MESSAGE) from exc
    target = follow_up_target(visits, service.deps.today())
    if target is None:
        raise KioskError(404, "There is no recent visit to follow up.")
    fulfilled = [v for v in visits if v.status == "fulfilled" and v.target == target]
    visit = max(fulfilled, key=lambda v: v.date) if fulfilled else None
    return {
        "target": target,
        "target_name": service.deps.bank.targets.get(target, target),
        "practitioner_name": visit.practitioner_name if visit else None,
        "last_visit": visit.date.isoformat() if visit else None,
    }
