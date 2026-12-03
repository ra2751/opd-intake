"""Simulated HIS endpoints (CLAUDE.md §6). FHIR R4-style resources in a searchset Bundle."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.his_sim import repo
from app.his_sim.schemas import AppointmentIn, AppointmentPatch, PatientIn
from app.his_sim.status import DB_TO_FHIR, FHIR_TO_DB, is_allowed

router = APIRouter()


class HisError(Exception):
    """An error returned as a FHIR OperationOutcome."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def operation_outcome(error: HisError) -> JSONResponse:
    body = {
        "resourceType": "OperationOutcome",
        "issue": [{"severity": "error", "code": error.code, "diagnostics": error.message}],
    }
    return JSONResponse(status_code=error.status_code, content=body)


def _engine(request: Request) -> AsyncEngine:
    return cast(AsyncEngine, request.app.state.engine)


def _bundle(resources: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "resourceType": "Bundle",
        "type": "searchset",
        "total": len(resources),
        "entry": [{"resource": r} for r in resources],
    }


def _iso(value: datetime) -> str:
    return value.isoformat()


def _patient_resource(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "resourceType": "Patient",
        "id": str(row["id"]),
        "name": [{"text": row["name"]}],
        "telecom": [{"system": "phone", "value": row["phone"]}],
        "gender": row["sex"],
        "address": [{"city": "Bengaluru", "district": row["locality"]}],
        "extension": [
            {"url": "age", "valueInteger": row["age"]},
            {"url": "distanceBand", "valueCode": row["distance_band"]},
        ],
    }


def _slot_resource(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "resourceType": "Slot",
        "id": str(row["id"]),
        "status": "free",
        "start": _iso(row["start_at"]),
        "end": _iso(row["end_at"]),
        "schedule": {
            "reference": f"Practitioner/{row['practitioner_id']}",
            "display": row["practitioner_name"],
        },
        "serviceCategory": [{"text": row["target_code"]}],
    }


def _practitioner_resource(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "resourceType": "Practitioner",
        "id": str(row["id"]),
        "name": [{"text": row["name"]}],
        "serviceCategory": [{"text": row["target_code"]}],
    }


def _appointment_resource(row: dict[str, Any]) -> dict[str, Any]:
    # `status` uses the database vocabulary from CLAUDE.md §5, not FHIR's Appointment status set.
    return {
        "resourceType": "Appointment",
        "id": str(row["id"]),
        "status": DB_TO_FHIR[row["status"]],
        "start": _iso(row["slot_start"]),
        "slot": [{"reference": f"Slot/{row['slot_id']}"}],
        "participant": [
            {"actor": {"reference": f"Patient/{row['patient_id']}"}, "status": "accepted"}
        ],
        "created": _iso(row["booked_at"]),
        "channel": row["channel"],
        "reminderSent": row["reminder_sent"],
    }


@router.get("/Practitioner")
async def list_practitioners(
    request: Request, target: Annotated[str | None, Query()] = None
) -> dict[str, Any]:
    async with _engine(request).connect() as conn:
        rows = await repo.practitioners(conn, target)
    return _bundle([_practitioner_resource(r) for r in rows])


@router.get("/Slot")
async def find_slots(
    request: Request,
    target: Annotated[str, Query(min_length=1, max_length=64)],
    date_: Annotated[date, Query(alias="date")],
) -> dict[str, Any]:
    async with _engine(request).connect() as conn:
        rows = await repo.free_slots(conn, target, date_)
    return _bundle([_slot_resource(r) for r in rows])


@router.get("/Patient")
async def search_patients(
    request: Request, phone: Annotated[str, Query(min_length=13, max_length=13)]
) -> dict[str, Any]:
    async with _engine(request).connect() as conn:
        rows = await repo.patients_by_phone(conn, phone)
    return _bundle([_patient_resource(r) for r in rows])


@router.get("/Patient/{patient_id}")
async def get_patient(request: Request, patient_id: UUID) -> dict[str, Any]:
    async with _engine(request).connect() as conn:
        row = await repo.patient(conn, patient_id)
    if row is None:
        raise HisError(404, "not-found", "patient not found")
    return _patient_resource(row)


@router.post("/Patient", status_code=201)
async def create_patient(request: Request, body: PatientIn) -> dict[str, Any]:
    payload = body.model_dump()
    try:
        async with _engine(request).begin() as conn:
            row = await repo.insert_patient(conn, payload)
    except IntegrityError as exc:
        raise HisError(409, "duplicate", "a patient with this phone already exists") from exc
    return _patient_resource(row)


@router.post("/Appointment", status_code=201)
async def book_appointment(request: Request, body: AppointmentIn) -> dict[str, Any]:
    try:
        async with _engine(request).begin() as conn:
            # Lock the slot row so two bookings for the same slot cannot both pass the check below.
            slot = await repo.slot_for_update(conn, body.slot_id)
            if slot is None:
                raise HisError(404, "not-found", "slot not found")
            if not await repo.patient_exists(conn, body.patient_id):
                raise HisError(404, "not-found", "patient not found")
            if await repo.slot_is_live_booked(conn, body.slot_id):
                raise HisError(409, "conflict", "slot is already booked")
            row = await repo.insert_appointment(
                conn, body.slot_id, body.patient_id, body.channel, slot["start_at"]
            )
    except IntegrityError as exc:
        # Backstop: the partial unique index on live appointments per slot (migration 0001).
        raise HisError(409, "conflict", "slot is already booked") from exc
    return _appointment_resource(row)


def _visit_resource(row: dict[str, Any]) -> dict[str, Any]:
    """Minimal projection for visit history: date, routing target, practitioner, status only."""
    return {
        "resourceType": "Appointment",
        "id": str(row["id"]),
        "status": DB_TO_FHIR[row["status"]],
        "start": _iso(row["slot_start"]),
        "serviceCategory": [{"text": row["target_code"]}],
        "practitioner": {
            "reference": f"Practitioner/{row['practitioner_id']}",
            "display": row["practitioner_name"],
        },
    }


@router.get("/Appointment")
async def search_visits(
    request: Request,
    patient: Annotated[UUID, Query()],
    past: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    async with _engine(request).connect() as conn:
        rows = await repo.visit_history(conn, patient, past)
    return _bundle([_visit_resource(r) for r in rows])


@router.get("/Appointment/{appointment_id}")
async def get_appointment(request: Request, appointment_id: UUID) -> dict[str, Any]:
    async with _engine(request).connect() as conn:
        row = await repo.appointment(conn, appointment_id)
    if row is None:
        raise HisError(404, "not-found", "appointment not found")
    return _appointment_resource(row)


@router.patch("/Appointment/{appointment_id}")
async def update_appointment(
    request: Request, appointment_id: UUID, body: AppointmentPatch
) -> dict[str, Any]:
    target = FHIR_TO_DB[body.status]
    async with _engine(request).begin() as conn:
        current = await repo.appointment_for_update(conn, appointment_id)
        if current is None:
            raise HisError(404, "not-found", "appointment not found")
        if not is_allowed(current["status"], target):
            raise HisError(
                409,
                "conflict",
                f"cannot change appointment from {DB_TO_FHIR[current['status']]} to {body.status}",
            )
        row = await repo.set_appointment_status(conn, appointment_id, target)
    if row is None:
        raise HisError(404, "not-found", "appointment not found")
    return _appointment_resource(row)
