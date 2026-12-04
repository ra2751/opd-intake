"""SQL for the simulated HIS. All queries are parameterised and read or write schema his only."""

from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

TZ = "Asia/Kolkata"

PRACTITIONERS = text(
    """
    SELECT p.id, p.name, d.code AS target_code
    FROM his.practitioners p
    JOIN his.departments d ON d.id = p.department_id
    WHERE p.active AND (CAST(:target AS text) IS NULL OR d.code = :target)
    ORDER BY d.code, p.name
    """
)

FREE_SLOTS = text(
    """
    SELECT s.id, s.start_at, s.end_at, p.id AS practitioner_id,
           p.name AS practitioner_name, d.code AS target_code
    FROM his.slots s
    JOIN his.practitioners p ON p.id = s.practitioner_id
    JOIN his.departments d ON d.id = p.department_id
    WHERE d.code = :target
      AND (s.start_at AT TIME ZONE 'Asia/Kolkata')::date = :day
      AND NOT EXISTS (
          SELECT 1 FROM his.appointments a
          WHERE a.slot_id = s.id AND a.status <> 'cancelled'
      )
    ORDER BY s.start_at, p.name
    """
)

SLOT_FOR_UPDATE = text("SELECT id, start_at, end_at FROM his.slots WHERE id = :id FOR UPDATE")

LIVE_APPOINTMENT_ON_SLOT = text(
    "SELECT 1 FROM his.appointments WHERE slot_id = :id AND status <> 'cancelled' LIMIT 1"
)

PATIENT_EXISTS = text("SELECT 1 FROM his.patients WHERE id = :id")

INSERT_APPOINTMENT = text(
    """
    INSERT INTO his.appointments
        (slot_id, patient_id, status, channel, booked_at, slot_start, reminder_sent)
    VALUES (:slot_id, :patient_id, 'booked', :channel, now(), :slot_start, false)
    RETURNING id, slot_id, patient_id, status, channel, booked_at, slot_start, reminder_sent
    """
)

APPOINTMENT_FOR_UPDATE = text(
    """
    SELECT id, slot_id, patient_id, status, channel, booked_at, slot_start, reminder_sent
    FROM his.appointments WHERE id = :id FOR UPDATE
    """
)

VISIT_HISTORY = text(
    """
    SELECT a.id, a.status, a.slot_start, d.code AS target_code,
           p.id AS practitioner_id, p.name AS practitioner_name
    FROM his.appointments a
    JOIN his.slots s ON s.id = a.slot_id
    JOIN his.practitioners p ON p.id = s.practitioner_id
    JOIN his.departments d ON d.id = p.department_id
    WHERE a.patient_id = :patient
      AND (CAST(:past AS boolean) IS FALSE OR a.slot_start < now())
    ORDER BY a.slot_start DESC
    """
)

UPDATE_APPOINTMENT_STATUS = text(
    """
    UPDATE his.appointments
    SET status = :status,
        arrived_at = CASE WHEN :status = 'arrived' THEN now() ELSE arrived_at END
    WHERE id = :id
    RETURNING id, slot_id, patient_id, status, channel, booked_at, slot_start, reminder_sent
    """
)

GET_APPOINTMENT = text(
    """
    SELECT id, slot_id, patient_id, status, channel, booked_at, slot_start, reminder_sent
    FROM his.appointments WHERE id = :id
    """
)

PATIENT_COLUMNS = "id, phone, name, age, sex, locality, distance_band, created_at"
GET_PATIENT = text(f"SELECT {PATIENT_COLUMNS} FROM his.patients WHERE id = :id")
PATIENTS_BY_PHONE = text(f"SELECT {PATIENT_COLUMNS} FROM his.patients WHERE phone = :phone")
INSERT_PATIENT = text(
    f"""
    INSERT INTO his.patients (phone, name, age, sex, locality, distance_band)
    VALUES (:phone, :name, :age, :sex, :locality, :distance_band)
    RETURNING {PATIENT_COLUMNS}
    """
)


async def practitioners(conn: AsyncConnection, target: str | None) -> list[dict[str, Any]]:
    result = await conn.execute(PRACTITIONERS, {"target": target})
    return [dict(r) for r in result.mappings()]


async def free_slots(conn: AsyncConnection, target: str, day: date) -> list[dict[str, Any]]:
    result = await conn.execute(FREE_SLOTS, {"target": target, "day": day})
    return [dict(r) for r in result.mappings()]


async def slot_for_update(conn: AsyncConnection, slot_id: UUID) -> dict[str, Any] | None:
    row = (await conn.execute(SLOT_FOR_UPDATE, {"id": slot_id})).mappings().first()
    return dict(row) if row else None


async def slot_is_live_booked(conn: AsyncConnection, slot_id: UUID) -> bool:
    return (await conn.execute(LIVE_APPOINTMENT_ON_SLOT, {"id": slot_id})).first() is not None


async def patient_exists(conn: AsyncConnection, patient_id: UUID) -> bool:
    return (await conn.execute(PATIENT_EXISTS, {"id": patient_id})).first() is not None


async def insert_appointment(
    conn: AsyncConnection, slot_id: UUID, patient_id: UUID, channel: str, slot_start: Any
) -> dict[str, Any]:
    params = {
        "slot_id": slot_id,
        "patient_id": patient_id,
        "channel": channel,
        "slot_start": slot_start,
    }
    row = (await conn.execute(INSERT_APPOINTMENT, params)).mappings().one()
    return dict(row)


async def appointment_for_update(
    conn: AsyncConnection, appointment_id: UUID
) -> dict[str, Any] | None:
    row = (await conn.execute(APPOINTMENT_FOR_UPDATE, {"id": appointment_id})).mappings().first()
    return dict(row) if row else None


async def visit_history(
    conn: AsyncConnection, patient_id: UUID, past: bool
) -> list[dict[str, Any]]:
    result = await conn.execute(VISIT_HISTORY, {"patient": patient_id, "past": past})
    return [dict(r) for r in result.mappings()]


async def set_appointment_status(
    conn: AsyncConnection, appointment_id: UUID, status: str
) -> dict[str, Any] | None:
    row = (
        (await conn.execute(UPDATE_APPOINTMENT_STATUS, {"id": appointment_id, "status": status}))
        .mappings()
        .first()
    )
    return dict(row) if row else None


async def appointment(conn: AsyncConnection, appointment_id: UUID) -> dict[str, Any] | None:
    row = (await conn.execute(GET_APPOINTMENT, {"id": appointment_id})).mappings().first()
    return dict(row) if row else None


async def patient(conn: AsyncConnection, patient_id: UUID) -> dict[str, Any] | None:
    row = (await conn.execute(GET_PATIENT, {"id": patient_id})).mappings().first()
    return dict(row) if row else None


async def patients_by_phone(conn: AsyncConnection, phone: str) -> list[dict[str, Any]]:
    result = await conn.execute(PATIENTS_BY_PHONE, {"phone": phone})
    return [dict(r) for r in result.mappings()]


async def insert_patient(conn: AsyncConnection, body: dict[str, Any]) -> dict[str, Any]:
    row = (await conn.execute(INSERT_PATIENT, body)).mappings().one()
    return dict(row)
