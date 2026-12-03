"""Load a generated dataset into the his schema of the selected database.

Replaces this dataset's rows in his (appointments, slots, practitioners, patients). The routing
target rows in his.departments are migration seed data and are left alone. Runs in one transaction.
"""

from __future__ import annotations

import asyncpg

from data.generators.generate import Dataset

LOCAL_HOSTS = {"localhost", "127.0.0.1"}


async def load_dataset(
    host: str,
    port: int,
    user: str,
    password: str,
    database: str,
    ds: Dataset,
) -> dict[str, int]:
    ssl = None if host in LOCAL_HOSTS else "require"
    conn = await asyncpg.connect(
        host=host, port=port, user=user, password=password, database=database, ssl=ssl, timeout=30
    )
    try:
        async with conn.transaction():
            dept_rows = await conn.fetch("SELECT id, code FROM his.departments")
            dept_id = {r["code"]: r["id"] for r in dept_rows}
            for table in ("appointments", "slots", "practitioners", "patients"):
                await conn.execute(f"DELETE FROM his.{table}")

            await conn.copy_records_to_table(
                "patients",
                schema_name="his",
                columns=[
                    "id",
                    "phone",
                    "name",
                    "age",
                    "sex",
                    "locality",
                    "distance_band",
                    "created_at",
                ],
                records=[
                    (p.id, p.phone, p.name, p.age, p.sex, p.locality, p.distance_band, p.created_at)
                    for p in ds.patients
                ],
            )
            await conn.copy_records_to_table(
                "practitioners",
                schema_name="his",
                columns=["id", "department_id", "name", "active"],
                records=[(p.id, dept_id[p.target_code], p.name, True) for p in ds.practitioners],
            )
            await conn.copy_records_to_table(
                "slots",
                schema_name="his",
                columns=["id", "practitioner_id", "start_at", "end_at"],
                records=[(s.id, s.practitioner_id, s.start_at, s.end_at) for s in ds.slots],
            )
            await conn.copy_records_to_table(
                "appointments",
                schema_name="his",
                columns=[
                    "id",
                    "slot_id",
                    "patient_id",
                    "status",
                    "channel",
                    "booked_at",
                    "slot_start",
                    "reminder_sent",
                ],
                records=[
                    (
                        a.id,
                        a.slot_id,
                        a.patient_id,
                        a.status,
                        a.channel,
                        a.booked_at,
                        a.slot_start,
                        a.reminder_sent,
                    )
                    for a in ds.appointments
                ],
            )
        counts = {}
        for table in ("practitioners", "patients", "slots", "appointments"):
            counts[table] = await conn.fetchval(f"SELECT count(*) FROM his.{table}")
        return counts
    finally:
        await conn.close()
