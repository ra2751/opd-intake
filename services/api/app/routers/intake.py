"""Kiosk intake endpoints (CLAUDE.md §6). After check-in, calls carry X-Session-Token."""

from __future__ import annotations

from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Body, Header, Request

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

router = APIRouter(prefix="/api/intake", tags=["intake"])
Token = Annotated[str | None, Header(alias="X-Session-Token")]


def _service(request: Request) -> IntakeService:
    service = cast(IntakeService | None, getattr(request.app.state, "intake", None))
    if service is None:
        raise KioskError(503, FRONT_DESK_MESSAGE)
    return service


@router.post("/sessions", status_code=201)
async def check_in(request: Request, body: Annotated[CheckInRequest, Body()]) -> CheckInResponse:
    return await _service(request).check_in(body)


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
