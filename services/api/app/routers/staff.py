"""Front-desk console (T12): live queue, alerts (acknowledge -> resolve), accept/override, undo
no-show.

Roles: front_desk, manager, admin. Marking a red-flag alert as a false alarm is the T10b endpoint
(app/routers/learning.py). Every write is audited (app.audit_log).

After an override the patient needs a slot in the new clinic: the router books the first free
one through the HIS adapter (over HTTP, CLAUDE.md §4) and cancels the old appointment. If none is
free, or the HIS cannot be reached, the session is flagged for staff to give a time. The token
number stays the same, so the patient's slip stays valid.
"""

from __future__ import annotations

import contextlib
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.service import IntakeService
from app.auth.roles import Actor, require_roles
from app.his_adapter.client import HisClient, HisError
from app.learning.queue import LearningError
from app.llm.redaction import redact
from app.questions.bank import load_bank
from app.safety.rules import load_rules
from app.staff import console
from app.staff.kiosks import kiosk_locations

router = APIRouter(prefix="/api/staff", tags=["staff"])
Desk = Annotated[Actor, Depends(require_roles("front_desk", "manager", "admin"))]
BANK = load_bank()
NAMES: dict[str, str] = dict(BANK.targets)
RULES = load_rules()
REBOOK_DAYS_AHEAD = 7


def _engine(request: Request) -> AsyncEngine:
    return cast(AsyncEngine, request.app.state.engine)


def _http(exc: LearningError) -> HTTPException:
    return HTTPException(exc.status, exc.message)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["accept", "override"]
    target: str | None = None
    reason: str | None = Field(default=None, max_length=300)


class UndoNoShow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=3, max_length=300)


@router.get("/queue")
async def queue(
    request: Request, _actor: Desk, day: Annotated[date | None, Query(alias="date")] = None
) -> dict[str, Any]:
    """Today's kiosk sessions (newest first) with flags, and the open red-flag alerts. The
    console polls this every 5 seconds."""
    target = day or console.ist_today()
    async with _engine(request).connect() as conn:
        live = await console.live_queue(conn, RULES, NAMES, target, kiosk_locations())
        live["no_shows"] = await console.no_shows(conn, NAMES, target)
    live["targets"] = [{"code": c, "name": n} for c, n in NAMES.items()]
    return live


@router.post("/red-flag-events/{event_id}/acknowledge")
async def acknowledge(request: Request, event_id: int, actor: Desk) -> dict[str, Any]:
    """Staff on the way: records who and when on the alert (audited)."""
    try:
        async with _engine(request).begin() as conn:
            return await console.acknowledge_alert(conn, event_id, actor)
    except LearningError as exc:
        raise _http(exc) from exc


@router.post("/red-flag-events/{event_id}/resolve")
async def resolve(request: Request, event_id: int, actor: Desk) -> dict[str, Any]:
    """The patient has been taken care of: the alert leaves the active list (audited)."""
    try:
        async with _engine(request).begin() as conn:
            return await console.resolve_alert(conn, event_id, actor)
    except LearningError as exc:
        raise _http(exc) from exc


async def _rebook(his: HisClient, target: str, patient_id: str) -> dict[str, Any] | None:
    now = datetime.now(console.IST)
    for offset in range(REBOOK_DAYS_AHEAD):
        for slot in await his.find_slots(target, now.date() + timedelta(days=offset)):
            if slot.start <= now:
                continue
            try:
                await his.book_appointment(slot.id, patient_id, channel="walk_in")
            except HisError:
                continue  # taken in the meantime
            return {
                "id": slot.id,
                "start": slot.start.isoformat(),
                "practitioner_name": slot.practitioner_name,
            }
    return None


@router.post("/sessions/{session_id}/decision")
async def decision(
    request: Request, session_id: UUID, body: Decision, actor: Desk
) -> dict[str, Any]:
    if body.action == "override" and body.target not in NAMES:
        raise HTTPException(422, "Choose one of the clinics.")
    engine = _engine(request)
    try:
        async with engine.begin() as conn:
            result = await console.decide(
                conn, session_id, actor, body.action, body.target, body.reason
            )
    except LearningError as exc:
        raise _http(exc) from exc
    old_slot = result["slot_id"]
    if body.action == "override" and old_slot:
        result["slot"] = await _move_booking(request, session_id, actor, old_slot, result)
    return result


async def _move_booking(
    request: Request, session_id: UUID, actor: Actor, old_slot: str, result: dict[str, Any]
) -> dict[str, Any] | None:
    engine = _engine(request)
    async with engine.connect() as conn:
        found = (
            (
                await conn.execute(
                    text(
                        "SELECT s.patient_ref, a.id AS appointment_id FROM app.intake_sessions s "
                        f"LEFT JOIN his.appointments a ON {console.SESSION_APPOINTMENT} "
                        "AND a.status IN ('booked', 'arrived') WHERE s.id = :s"
                    ),
                    {"s": session_id},
                )
            )
            .mappings()
            .first()
        )
    service = cast(IntakeService | None, request.app.state.intake)
    new_slot: dict[str, Any] | None = None
    if service is not None and found is not None and found["patient_ref"]:
        # A HIS failure keeps whatever was already booked; no new slot means staff give a time.
        with contextlib.suppress(HisError):
            async with service.deps.his() as his:
                new_slot = await _rebook(his, result["final_target"], str(found["patient_ref"]))
                if new_slot is not None and found["appointment_id"]:
                    await his.update_appointment(str(found["appointment_id"]), "cancelled")
    async with engine.begin() as conn:
        await console.record_rebooking(conn, session_id, actor, old_slot, new_slot)
    return new_slot


@router.post("/appointments/{appointment_id}/undo-no-show")
async def undo_no_show(
    request: Request, appointment_id: UUID, body: UndoNoShow, actor: Desk
) -> dict[str, Any]:
    try:
        async with _engine(request).begin() as conn:
            return await console.undo_no_show(
                conn, appointment_id, actor, redact(body.reason.strip()).text
            )
    except LearningError as exc:
        raise _http(exc) from exc
