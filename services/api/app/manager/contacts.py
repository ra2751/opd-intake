"""The no-show list's "Done" tick (T12 step 2c): staff mark a high-risk appointment as
contacted (reminder sent or called), so the console can show how many were reached.

Front desk, manager and admin may tick or untick; each change writes the audit log with who,
when and the before/after state. The tick never changes the appointment or the risk score:
the no-show score is used only to add reminders, never to deny or move care.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.roles import Actor
from app.learning.queue import audit


class ContactError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


async def contacts_for(conn: AsyncConnection, ids: list[str]) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    rows = await conn.execute(
        text(
            "SELECT appointment_id, changed_at, changed_by FROM app.noshow_contacts "
            "WHERE contacted AND appointment_id::text = ANY(:ids)"
        ),
        {"ids": ids},
    )
    return {
        str(r["appointment_id"]): {"at": r["changed_at"].isoformat(), "by": r["changed_by"]}
        for r in rows.mappings()
    }


async def set_contacted(
    conn: AsyncConnection, actor: Actor, appointment_id: UUID, done: bool
) -> dict[str, Any]:
    exists = (
        await conn.execute(
            text("SELECT status FROM his.appointments WHERE id = :a"), {"a": appointment_id}
        )
    ).first()
    if exists is None:
        raise ContactError(404, "Appointment not found")
    before = (await contacts_for(conn, [str(appointment_id)])).get(str(appointment_id))
    if done == (before is not None):
        raise ContactError(409, "Already marked done" if done else "Not marked done")
    await conn.execute(
        text(
            "INSERT INTO app.noshow_contacts (appointment_id, contacted, changed_by, role) "
            "VALUES (:a, :d, :by, :r) ON CONFLICT (appointment_id) DO UPDATE SET "
            "contacted = EXCLUDED.contacted, changed_at = now(), "
            "changed_by = EXCLUDED.changed_by, role = EXCLUDED.role"
        ),
        {"a": appointment_id, "d": done, "by": actor.id, "r": actor.role},
    )
    after = (await contacts_for(conn, [str(appointment_id)])).get(str(appointment_id))
    await audit(conn, actor, "noshow_contacted", "appointment", str(appointment_id),
                {"contacted": before}, {"contacted": after})  # fmt: skip
    return {"appointment_id": str(appointment_id), "contacted": after}
