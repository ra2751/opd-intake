"""T4: the adapter books and cancels a slot over real HTTP; a taken slot gives 409."""

import asyncio
import uuid
from datetime import date
from uuid import UUID

import asyncpg
import pytest

from app.db.url import to_async_url
from app.his_adapter import HisClient, HisError, SlotTakenError

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("migrated_test_db")]


def _unique_phone() -> str:
    return f"+917{uuid.uuid4().int % 1_000_000_000:09d}"


def _slot_ids(client: HisClient, day: date) -> list[str]:
    return [s.id for s in client.find_slots("GM", day)]


def test_book_and_cancel_a_slot_over_http(
    his_base_url: str, fresh_slot: dict[str, object], fresh_patient: UUID
) -> None:
    client = HisClient(his_base_url)
    slot_id = str(fresh_slot["slot_id"])
    day = fresh_slot["day"]
    assert isinstance(day, date)

    assert slot_id in _slot_ids(client, day)

    appt = client.book_appointment(slot_id, str(fresh_patient), channel="pre_booked")
    assert appt.status == "booked"
    assert appt.slot_id == slot_id
    assert slot_id not in _slot_ids(client, day)

    cancelled = client.update_appointment(appt.id, "cancelled")
    assert cancelled.status == "cancelled"
    assert slot_id in _slot_ids(client, day)


def test_booking_a_taken_slot_returns_409(
    his_base_url: str,
    fresh_slot: dict[str, object],
    fresh_patient: UUID,
    test_database_url: str,
) -> None:
    client = HisClient(his_base_url)
    slot_id = str(fresh_slot["slot_id"])
    first = client.book_appointment(slot_id, str(fresh_patient))

    other = client.create_patient(phone=_unique_phone(), name="Second Patient", age=50)
    try:
        with pytest.raises(SlotTakenError) as info:
            client.book_appointment(slot_id, other.id)
        assert info.value.status == 409
        assert info.value.code == "conflict"
    finally:
        client.update_appointment(first.id, "cancelled")
        asyncio.run(_delete_patient(test_database_url, UUID(other.id)))


def test_unknown_slot_is_404_with_operation_outcome(his_base_url: str, fresh_patient: UUID) -> None:
    client = HisClient(his_base_url)
    with pytest.raises(HisError) as info:
        client.book_appointment("00000000-0000-4000-8000-000000000000", str(fresh_patient))
    assert info.value.status == 404
    assert info.value.message == "slot not found"


def test_patient_create_lookup_and_duplicate_phone(
    his_base_url: str, test_database_url: str
) -> None:
    client = HisClient(his_base_url)
    phone = _unique_phone()
    created = client.create_patient(phone=phone, name="Lookup Patient", age=20, sex="male")
    try:
        found = client.get_patient(patient_id=created.id)
        assert found is not None
        assert found.name == "Lookup Patient"
        assert client.get_patient(phone=phone) is not None
        assert client.get_patient(patient_id="00000000-0000-4000-8000-000000000000") is None
        with pytest.raises(HisError) as info:
            client.create_patient(phone=phone, name="Duplicate")
        assert info.value.status == 409
    finally:
        asyncio.run(_delete_patient(test_database_url, UUID(created.id)))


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
