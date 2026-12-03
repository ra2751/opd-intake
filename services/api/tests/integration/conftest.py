"""Run the simulated HIS as a real HTTP server on the test database, for adapter tests."""

import socket
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any
from uuid import UUID

import asyncpg
import pytest
import uvicorn

from app.db.url import to_async_url
from app.main import create_app


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="session")
def his_base_url(migrated_test_db: str) -> Iterator[str]:
    port = _free_port()
    app = create_app(database_url=migrated_test_db)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("simulated HIS server did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


async def _connect(raw: str) -> asyncpg.Connection:
    url = to_async_url(raw)
    return await asyncpg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        database=url.database,
        timeout=15,
    )


@pytest.fixture
def fresh_slot(test_database_url: str) -> Iterator[dict[str, Any]]:
    """One practitioner with one 10-minute slot in 2031, committed; removed after the test.

    2031 is outside the seeded window, so this slot never collides with generated data.
    """
    import asyncio

    async def create() -> dict[str, Any]:
        conn = await _connect(test_database_url)
        try:
            dept = await conn.fetchval("SELECT id FROM his.departments WHERE code = 'GM'")
            prac = await conn.fetchval(
                "INSERT INTO his.practitioners (department_id, name) VALUES ($1, 'Test Doctor') "
                "RETURNING id",
                dept,
            )
            slot = await conn.fetchrow(
                "INSERT INTO his.slots (practitioner_id, start_at, end_at) VALUES ($1, "
                "'2031-03-03 10:00+05:30', '2031-03-03 10:10+05:30') RETURNING id, start_at",
                prac,
            )
            return {"practitioner_id": prac, "slot_id": slot["id"], "day": date(2031, 3, 3)}
        finally:
            await conn.close()

    async def remove(ids: dict[str, Any]) -> None:
        conn = await _connect(test_database_url)
        try:
            await conn.execute("DELETE FROM his.appointments WHERE slot_id = $1", ids["slot_id"])
            await conn.execute("DELETE FROM his.slots WHERE id = $1", ids["slot_id"])
            await conn.execute(
                "DELETE FROM his.practitioners WHERE id = $1", ids["practitioner_id"]
            )
        finally:
            await conn.close()

    ids = asyncio.run(create())
    yield ids
    asyncio.run(remove(ids))


@pytest.fixture
def fresh_patient(test_database_url: str) -> Iterator[UUID]:
    import asyncio

    async def remove(patient_id: UUID) -> None:
        conn = await _connect(test_database_url)
        try:
            await conn.execute("DELETE FROM his.appointments WHERE patient_id = $1", patient_id)
            await conn.execute("DELETE FROM his.patients WHERE id = $1", patient_id)
        finally:
            await conn.close()

    async def create() -> UUID:
        conn = await _connect(test_database_url)
        try:
            phone = f"+918{uuid.uuid4().int % 1_000_000_000:09d}"
            pid = await conn.fetchval(
                "INSERT INTO his.patients (phone, name, age, sex, distance_band) "
                "VALUES ($1, 'Test Patient', 34, 'female', 'near') RETURNING id",
                phone,
            )
            return UUID(str(pid))
        finally:
            await conn.close()

    patient_id = asyncio.run(create())
    yield patient_id
    asyncio.run(remove(patient_id))


@pytest.fixture
def past_visit(test_database_url: str, fresh_patient: UUID) -> Iterator[dict[str, Any]]:
    """A completed visit for fresh_patient on 2025-06-02 (in the past), committed; removed after."""
    import asyncio

    async def create() -> dict[str, Any]:
        conn = await _connect(test_database_url)
        try:
            dept = await conn.fetchval("SELECT id FROM his.departments WHERE code = 'CARDIO'")
            prac = await conn.fetchval(
                "INSERT INTO his.practitioners (department_id, name) VALUES ($1, 'Past Doctor') "
                "RETURNING id",
                dept,
            )
            slot = await conn.fetchval(
                "INSERT INTO his.slots (practitioner_id, start_at, end_at) VALUES ($1, "
                "'2025-06-02 10:00+05:30', '2025-06-02 10:10+05:30') RETURNING id",
                prac,
            )
            appt = await conn.fetchval(
                "INSERT INTO his.appointments (slot_id, patient_id, status, channel, slot_start) "
                "VALUES ($1, $2, 'completed', 'pre_booked', '2025-06-02 10:00+05:30') RETURNING id",
                slot,
                fresh_patient,
            )
            return {"appointment_id": appt, "slot_id": slot, "practitioner_id": prac}
        finally:
            await conn.close()

    async def remove(ids: dict[str, Any]) -> None:
        conn = await _connect(test_database_url)
        try:
            await conn.execute("DELETE FROM his.appointments WHERE id = $1", ids["appointment_id"])
            await conn.execute("DELETE FROM his.slots WHERE id = $1", ids["slot_id"])
            await conn.execute(
                "DELETE FROM his.practitioners WHERE id = $1", ids["practitioner_id"]
            )
        finally:
            await conn.close()

    ids = asyncio.run(create())
    yield ids
    asyncio.run(remove(ids))


async def _can_connect(raw: str) -> bool:
    try:
        conn = await _connect(raw)
    except (OSError, asyncpg.PostgresError):
        return False
    await conn.close()
    return True


@pytest.fixture(scope="session")
def runtime_db_url(migrated_test_db: str) -> str:
    """The app_runtime login role on the test database (what the API uses at runtime).

    Locally, RUNTIME_DATABASE_URL from `make runtime-role` is used if it still works. Otherwise
    (CI, or a restarted container) a fresh random password is set for this run.
    """
    import asyncio
    import secrets

    from app.config import read_env
    from app.db.runtime_role import runtime_url, set_password

    existing = read_env("RUNTIME_DATABASE_URL")
    local = existing is not None and to_async_url(existing).host in ("127.0.0.1", "localhost")
    if existing and local and asyncio.run(_can_connect(existing)):
        return existing
    password = secrets.token_urlsafe(24)
    asyncio.run(set_password(migrated_test_db, password))
    return runtime_url(migrated_test_db, password)
