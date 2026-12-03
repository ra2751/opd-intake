"""audit_log is append-only for the app_api role and for the table owner.

Every probe runs inside a transaction that is always rolled back, so no rows persist.
Needs a live database (DATABASE_URL); skipped otherwise.
"""

import asyncio
from collections.abc import Awaitable, Callable

import asyncpg
import pytest

from app.db.url import read_database_url, to_async_url

_RAW_URL = read_database_url()

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(_RAW_URL is None, reason="DATABASE_URL not set"),
]

INSERT_SQL = (
    "INSERT INTO app.audit_log (actor_id, role, action, entity, entity_id) "
    "VALUES ('test', 'admin', 'probe', 'test', 'probe')"
)


async def _connect() -> asyncpg.Connection:
    assert _RAW_URL is not None
    url = to_async_url(_RAW_URL)
    return await asyncpg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        database=url.database,
        ssl="require",
        timeout=15,
    )


async def _in_rolled_back_txn(
    body: Callable[[asyncpg.Connection], Awaitable[None]], *, as_app_api: bool
) -> None:
    conn = await _connect()
    tx = conn.transaction()
    await tx.start()
    try:
        if as_app_api:
            await conn.execute("SET LOCAL ROLE app_api")
        await body(conn)
    finally:
        await tx.rollback()
        await conn.close()


def _run(body: Callable[[asyncpg.Connection], Awaitable[None]], *, as_app_api: bool) -> None:
    asyncio.run(_in_rolled_back_txn(body, as_app_api=as_app_api))


async def _insert_then(conn: asyncpg.Connection, sql: str) -> None:
    await conn.execute(INSERT_SQL)
    # Savepoint: a failed probe rolls back to here, so the outer transaction stays usable.
    async with conn.transaction():
        await conn.execute(sql)


def test_app_api_can_append_to_audit_log() -> None:
    async def body(conn: asyncpg.Connection) -> None:
        await conn.execute(INSERT_SQL)
        count = await conn.fetchval("SELECT count(*) FROM app.audit_log WHERE action = 'probe'")
        assert count == 1

    _run(body, as_app_api=True)


def test_app_api_cannot_update_audit_log() -> None:
    async def body(conn: asyncpg.Connection) -> None:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await _insert_then(conn, "UPDATE app.audit_log SET action = 'x' WHERE action = 'probe'")

    _run(body, as_app_api=True)


def test_app_api_cannot_delete_audit_log() -> None:
    async def body(conn: asyncpg.Connection) -> None:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await _insert_then(conn, "DELETE FROM app.audit_log WHERE action = 'probe'")

    _run(body, as_app_api=True)


def test_app_api_cannot_truncate_audit_log() -> None:
    async def body(conn: asyncpg.Connection) -> None:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("TRUNCATE app.audit_log")

    _run(body, as_app_api=True)


def test_table_owner_is_also_blocked_by_trigger() -> None:
    async def body(conn: asyncpg.Connection) -> None:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await _insert_then(conn, "UPDATE app.audit_log SET action = 'x' WHERE action = 'probe'")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await _insert_then(conn, "DELETE FROM app.audit_log WHERE action = 'probe'")

    _run(body, as_app_api=False)
