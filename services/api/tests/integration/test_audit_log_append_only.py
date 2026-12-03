"""audit_log is append-only for the app_api role and for the table owner.

Every probe runs inside a transaction that is always rolled back, so no rows persist.
Runs against TEST_DATABASE_URL after `alembic upgrade head`; never against Supabase.
"""

import asyncio
from collections.abc import Awaitable, Callable

import asyncpg
import pytest

from app.db.url import to_async_url

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("migrated_test_db")]

INSERT_SQL = (
    "INSERT INTO app.audit_log (actor_id, role, action, entity, entity_id) "
    "VALUES ('test', 'admin', 'probe', 'test', 'probe')"
)

Body = Callable[[asyncpg.Connection], Awaitable[None]]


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


async def _in_rolled_back_txn(raw: str, body: Body, *, as_app_api: bool) -> None:
    conn = await _connect(raw)
    tx = conn.transaction()
    await tx.start()
    try:
        if as_app_api:
            await conn.execute("SET LOCAL ROLE app_api")
        await body(conn)
    finally:
        await tx.rollback()
        await conn.close()


def _run(raw: str, body: Body, *, as_app_api: bool) -> None:
    asyncio.run(_in_rolled_back_txn(raw, body, as_app_api=as_app_api))


async def _insert_then(conn: asyncpg.Connection, sql: str) -> None:
    await conn.execute(INSERT_SQL)
    # Savepoint: a failed probe rolls back to here, so the outer transaction stays usable.
    async with conn.transaction():
        await conn.execute(sql)


def test_app_api_can_append_to_audit_log(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        await conn.execute(INSERT_SQL)
        count = await conn.fetchval("SELECT count(*) FROM app.audit_log WHERE action = 'probe'")
        assert count == 1

    _run(test_database_url, body, as_app_api=True)


def test_app_api_cannot_update_audit_log(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await _insert_then(conn, "UPDATE app.audit_log SET action = 'x' WHERE action = 'probe'")

    _run(test_database_url, body, as_app_api=True)


def test_app_api_cannot_delete_audit_log(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await _insert_then(conn, "DELETE FROM app.audit_log WHERE action = 'probe'")

    _run(test_database_url, body, as_app_api=True)


def test_app_api_cannot_truncate_audit_log(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("TRUNCATE app.audit_log")

    _run(test_database_url, body, as_app_api=True)


def test_table_owner_is_also_blocked_by_trigger(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await _insert_then(conn, "UPDATE app.audit_log SET action = 'x' WHERE action = 'probe'")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await _insert_then(conn, "DELETE FROM app.audit_log WHERE action = 'probe'")

    _run(test_database_url, body, as_app_api=False)
