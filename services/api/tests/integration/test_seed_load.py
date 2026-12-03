"""Loading the seed dataset into the local test database is repeatable and passes SQL checks."""

import asyncio
from datetime import date

import asyncpg
import pytest
from data.generators.generate import generate
from data.generators.load import load_dataset

from app.db.url import to_async_url

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("migrated_test_db")]


def test_load_twice_gives_same_counts_and_no_double_bookings(test_database_url: str) -> None:
    ds = generate(42, date(2026, 12, 3))
    url = to_async_url(test_database_url)
    args = (
        url.host or "",
        url.port or 5432,
        url.username or "",
        url.password or "",
        url.database or "",
    )

    first = asyncio.run(load_dataset(*args, ds))
    second = asyncio.run(load_dataset(*args, ds))

    assert (
        first
        == second
        == {
            "practitioners": 25,
            "patients": 5000,
            "slots": len(ds.slots),
            "appointments": len(ds.appointments),
        }
    )

    async def sql_checks() -> tuple[int, int, int]:
        conn = await asyncpg.connect(
            host=url.host,
            port=url.port,
            user=url.username,
            password=url.password,
            database=url.database,
        )
        try:
            double = await conn.fetchval(
                "SELECT count(*) FROM (SELECT slot_id FROM his.appointments "
                "WHERE status <> 'cancelled' GROUP BY slot_id HAVING count(*) > 1) d"
            )
            bad_age = await conn.fetchval(
                "SELECT count(*) FROM his.patients WHERE age NOT BETWEEN 1 AND 95"
            )
            targets = await conn.fetchval(
                "SELECT count(*) FROM his.departments WHERE is_routing_target"
            )
            return int(double), int(bad_age), int(targets)
        finally:
            await conn.close()

    double, bad_age, targets = asyncio.run(sql_checks())
    assert double == 0
    assert bad_age == 0
    assert targets == 8
