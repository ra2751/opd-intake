"""T4: async adapter over real HTTP: booking, cancelling, 409s, transitions, visit history."""

import asyncio
import uuid
from dataclasses import fields
from datetime import date
from typing import Any
from uuid import UUID

import asyncpg
import pytest

from app.db.url import to_async_url
from app.his_adapter import HisClient, HisError, SlotTakenError, VisitView

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("migrated_test_db")]


def _unique_phone() -> str:
    return f"+917{uuid.uuid4().int % 1_000_000_000:09d}"


async def _delete_patient(raw_url: str, patient_id: UUID) -> None:
    url = to_async_url(raw_url)
    conn = await asyncpg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        database=url.database,
        timeout=15,
    )
    try:
        await conn.execute("DELETE FROM his.appointments WHERE patient_id = $1", patient_id)
        await conn.execute("DELETE FROM his.patients WHERE id = $1", patient_id)
    finally:
        await conn.close()


async def _slot_ids(client: HisClient, day: date) -> list[str]:
    return [s.id for s in await client.find_slots("GM", day)]


def test_book_and_cancel_a_slot_over_http(
    his_base_url: str, fresh_slot: dict[str, Any], fresh_patient: UUID
) -> None:
    async def run() -> None:
        async with HisClient(his_base_url) as client:
            slot_id = str(fresh_slot["slot_id"])
            day: date = fresh_slot["day"]
            assert slot_id in await _slot_ids(client, day)

            appt = await client.book_appointment(slot_id, str(fresh_patient), channel="pre_booked")
            assert appt.status == "booked"
            assert slot_id not in await _slot_ids(client, day)

            cancelled = await client.update_appointment(appt.id, "cancelled")
            assert cancelled.status == "cancelled"
            assert slot_id in await _slot_ids(client, day)

    asyncio.run(run())


def test_booking_a_taken_slot_returns_409(
    his_base_url: str, fresh_slot: dict[str, Any], fresh_patient: UUID, test_database_url: str
) -> None:
    async def run() -> None:
        async with HisClient(his_base_url) as client:
            slot_id = str(fresh_slot["slot_id"])
            first = await client.book_appointment(slot_id, str(fresh_patient))
            other = await client.create_patient(
                phone=_unique_phone(), name="Second Patient", age=50
            )
            try:
                with pytest.raises(SlotTakenError) as info:
                    await client.book_appointment(slot_id, other.id)
                assert info.value.status == 409
                assert info.value.code == "conflict"
            finally:
                await client.update_appointment(first.id, "cancelled")
                await _delete_patient(test_database_url, UUID(other.id))

    asyncio.run(run())


def test_unknown_slot_is_404_with_operation_outcome(his_base_url: str, fresh_patient: UUID) -> None:
    async def run() -> None:
        async with HisClient(his_base_url) as client:
            with pytest.raises(HisError) as info:
                await client.book_appointment(
                    "00000000-0000-4000-8000-000000000000", str(fresh_patient)
                )
            assert info.value.status == 404
            assert info.value.message == "slot not found"

    asyncio.run(run())


def test_patient_create_lookup_and_duplicate_phone(
    his_base_url: str, test_database_url: str
) -> None:
    async def run() -> None:
        async with HisClient(his_base_url) as client:
            phone = _unique_phone()
            created = await client.create_patient(
                phone=phone, name="Lookup Patient", age=20, sex="male"
            )
            try:
                found = await client.get_patient(patient_id=created.id)
                assert found is not None
                assert found.name == "Lookup Patient"
                assert await client.get_patient(phone=phone) is not None
                assert await client.get_patient(patient_id=str(uuid.uuid4())) is None
                with pytest.raises(HisError) as info:
                    await client.create_patient(phone=phone, name="Duplicate")
                assert info.value.status == 409
            finally:
                await _delete_patient(test_database_url, UUID(created.id))

    asyncio.run(run())


def test_status_transitions_are_enforced(
    his_base_url: str, fresh_slot: dict[str, Any], fresh_patient: UUID
) -> None:
    async def run() -> None:
        async with HisClient(his_base_url) as client:
            slot_id = str(fresh_slot["slot_id"])
            appt = await client.book_appointment(slot_id, str(fresh_patient))

            # booked -> fulfilled is not allowed: the patient must arrive first.
            with pytest.raises(HisError) as info:
                await client.update_appointment(appt.id, "fulfilled")
            assert info.value.status == 409
            assert "booked to fulfilled" in info.value.message

            assert (await client.update_appointment(appt.id, "arrived")).status == "arrived"
            assert (await client.update_appointment(appt.id, "fulfilled")).status == "fulfilled"

            # fulfilled is final.
            with pytest.raises(HisError) as info:
                await client.update_appointment(appt.id, "cancelled")
            assert info.value.status == 409

    asyncio.run(run())


def test_no_show_is_final(
    his_base_url: str, fresh_slot: dict[str, Any], fresh_patient: UUID
) -> None:
    async def run() -> None:
        async with HisClient(his_base_url) as client:
            appt = await client.book_appointment(str(fresh_slot["slot_id"]), str(fresh_patient))
            assert (await client.update_appointment(appt.id, "noshow")).status == "noshow"
            with pytest.raises(HisError) as info:
                await client.update_appointment(appt.id, "arrived")
            assert info.value.status == 409

    asyncio.run(run())


def test_visit_history_returns_past_visits_only(
    his_base_url: str,
    past_visit: dict[str, Any],
    fresh_slot: dict[str, Any],
    fresh_patient: UUID,
) -> None:
    async def run() -> None:
        async with HisClient(his_base_url) as client:
            # A future booking for the same patient must not appear in the history.
            await client.book_appointment(str(fresh_slot["slot_id"]), str(fresh_patient))
            history = await client.get_visit_history(str(fresh_patient))

            assert len(history) == 1
            visit = history[0]
            assert isinstance(visit, VisitView)
            assert visit.date == date(2025, 6, 2)
            assert visit.target == "CARDIO"
            assert visit.practitioner_name == "Past Doctor"
            assert visit.status == "fulfilled"

    asyncio.run(run())


def test_visit_history_has_no_clinical_fields(
    his_base_url: str, past_visit: dict[str, Any], fresh_patient: UUID
) -> None:
    allowed = {f.name for f in fields(VisitView)}
    assert allowed == {"id", "date", "target", "practitioner_id", "practitioner_name", "status"}
    forbidden = {"diagnosis", "assessment", "likely_condition", "urgency", "treatment", "notes"}
    assert not (allowed & forbidden)

    async def run() -> None:
        async with HisClient(his_base_url) as client:
            history = await client.get_visit_history(str(fresh_patient))
            assert history
            assert set(vars(history[0])) == allowed

    asyncio.run(run())
