"""Schema rules from migration 0003: routing targets, default privileges, status CHECKs.

Probes run in transactions that are always rolled back. Runs against TEST_DATABASE_URL only.
"""

import asyncio
from collections.abc import Awaitable, Callable

import asyncpg
import pytest

from app.db.url import to_async_url

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("migrated_test_db")]

Body = Callable[[asyncpg.Connection], Awaitable[None]]

APPT_INSERT = "INSERT INTO his.appointments (slot_id, patient_id, status, channel, slot_start) "


async def _with_conn(raw: str, body: Body) -> None:
    url = to_async_url(raw)
    conn = await asyncpg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        database=url.database,
        timeout=15,
    )
    try:
        tx = conn.transaction()
        await tx.start()
        try:
            await body(conn)
        finally:
            await tx.rollback()
    finally:
        await conn.close()


def _run(raw: str, body: Body) -> None:
    asyncio.run(_with_conn(raw, body))


# ---- routing targets -------------------------------------------------------------------------


def test_exactly_eight_routing_targets_with_neurology_as_department(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        targets = await conn.fetch(
            "SELECT code, parent_id FROM his.departments WHERE is_routing_target ORDER BY code"
        )
        assert [r["code"] for r in targets] == [
            "CARDIO",
            "GM",
            "NEURO_EPILEPSY",
            "NEURO_HEADACHE",
            "NEURO_MOVEMENT",
            "NEURO_NEUROMUSCULAR",
            "NEURO_STROKE",
            "ORTHO",
        ]
        neuro = await conn.fetchval(
            "SELECT is_routing_target FROM his.departments WHERE code='NEURO'"
        )
        assert neuro is False
        children = await conn.fetchval(
            "SELECT count(*) FROM his.departments c JOIN his.departments p ON p.id = c.parent_id "
            "WHERE p.code = 'NEURO' AND c.is_routing_target"
        )
        assert children == 5
        gm = await conn.fetchval("SELECT is_routing_target FROM his.departments WHERE code='GM'")
        assert gm is True

    _run(test_database_url, body)


# ---- default privileges ----------------------------------------------------------------------


def test_new_app_table_gets_select_insert_update_but_not_delete(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        await conn.execute("CREATE TABLE app.probe_defaults (id int)")
        for priv, expected in [
            ("SELECT", True),
            ("INSERT", True),
            ("UPDATE", True),
            ("DELETE", False),
        ]:
            got = await conn.fetchval(
                "SELECT has_table_privilege('app_api', 'app.probe_defaults', $1)", priv
            )
            assert got is expected, priv

    _run(test_database_url, body)


def test_new_his_table_gets_select_insert_update_but_not_delete(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        await conn.execute("CREATE TABLE his.probe_defaults (id int)")
        for priv, expected in [
            ("SELECT", True),
            ("INSERT", True),
            ("UPDATE", True),
            ("DELETE", False),
        ]:
            got = await conn.fetchval(
                "SELECT has_table_privilege('app_api', 'his.probe_defaults', $1)", priv
            )
            assert got is expected, priv

    _run(test_database_url, body)


def test_audit_log_still_has_no_update_or_delete_for_app_api(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        for priv in ("UPDATE", "DELETE", "TRUNCATE"):
            got = await conn.fetchval(
                "SELECT has_table_privilege('app_api', 'app.audit_log', $1)", priv
            )
            assert got is False, priv

    _run(test_database_url, body)


# ---- CHECK constraints -----------------------------------------------------------------------


def test_intake_session_status_rejects_unknown_value(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        await conn.execute("INSERT INTO app.intake_sessions (status) VALUES ('in_progress')")
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute("INSERT INTO app.intake_sessions (status) VALUES ('diagnosed')")

    _run(test_database_url, body)


def test_staff_decision_accepts_only_accepted_or_overridden(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        await conn.execute("INSERT INTO app.intake_sessions (decision) VALUES ('overridden')")
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute("INSERT INTO app.intake_sessions (decision) VALUES ('approved')")

    _run(test_database_url, body)


async def _appointment_parents(conn: asyncpg.Connection) -> tuple[str, str]:
    dept = await conn.fetchval("SELECT id FROM his.departments WHERE code='GM'")
    prac = await conn.fetchval(
        "INSERT INTO his.practitioners (department_id, name) VALUES ($1, 'Probe') RETURNING id",
        dept,
    )
    slot = await conn.fetchval(
        "INSERT INTO his.slots (practitioner_id, start_at, end_at) "
        "VALUES ($1, now(), now() + interval '10 minutes') RETURNING id",
        prac,
    )
    patient = await conn.fetchval(
        "INSERT INTO his.patients (phone, name) VALUES ('+910000000000', 'Probe') RETURNING id"
    )
    return str(slot), str(patient)


def test_appointment_status_and_channel_are_pinned(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        slot, patient = await _appointment_parents(conn)
        await conn.execute(
            APPT_INSERT + "VALUES ($1, $2, 'no_show', 'walk_in', now())",
            slot,
            patient,
        )
        # Each expected failure gets a savepoint so the outer transaction stays usable.
        with pytest.raises(asyncpg.CheckViolationError):
            async with conn.transaction():
                await conn.execute(
                    APPT_INSERT + "VALUES ($1, $2, 'paid', 'walk_in', now())",
                    slot,
                    patient,
                )
        with pytest.raises(asyncpg.CheckViolationError):
            async with conn.transaction():
                await conn.execute(
                    APPT_INSERT + "VALUES ($1, $2, 'booked', 'online', now())",
                    slot,
                    patient,
                )

    _run(test_database_url, body)


def test_intake_session_status_defaults_to_started_and_is_required(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        status = await conn.fetchval(
            "INSERT INTO app.intake_sessions DEFAULT VALUES RETURNING status"
        )
        assert status == "started"
        with pytest.raises(asyncpg.NotNullViolationError):
            async with conn.transaction():
                await conn.execute("INSERT INTO app.intake_sessions (status) VALUES (NULL)")

    _run(test_database_url, body)


def test_app_api_has_no_delete_on_any_app_or_his_table(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        tables = await conn.fetch(
            "SELECT schemaname || '.' || tablename AS full_name FROM pg_tables "
            "WHERE schemaname IN ('app', 'his')"
        )
        assert len(tables) >= 13
        for row in tables:
            got = await conn.fetchval(
                "SELECT has_table_privilege('app_api', $1, 'DELETE')", row["full_name"]
            )
            assert got is False, row["full_name"]

    _run(test_database_url, body)


def test_patient_distance_band_is_pinned(test_database_url: str) -> None:
    async def body(conn: asyncpg.Connection) -> None:
        await conn.execute(
            "INSERT INTO his.patients (phone, name, distance_band) "
            "VALUES ('+919000000001', 'P', 'far')"
        )
        with pytest.raises(asyncpg.CheckViolationError):
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO his.patients (phone, name, distance_band) "
                    "VALUES ('+919000000002', 'Q', 'remote')"
                )

    _run(test_database_url, body)


# ---- runtime login role (migration 0007) ---------------------------------------------------------


def _as_runtime(runtime_db_url: str, sql: str) -> str | None:
    """Run one statement as app_runtime in a rolled-back transaction; return the error, if any."""
    outcome: list[str | None] = []

    async def body(conn: asyncpg.Connection) -> None:
        try:
            await conn.execute(sql)
            outcome.append(None)
        except asyncpg.PostgresError as exc:
            outcome.append(type(exc).__name__)

    _run(runtime_db_url, body)
    return outcome[0]


def test_runtime_role_can_read_and_write_intake_and_checkpoint_tables(runtime_db_url: str) -> None:
    assert _as_runtime(runtime_db_url, "SELECT count(*) FROM app.intake_sessions") is None
    assert _as_runtime(runtime_db_url, "SELECT count(*) FROM checkpoints") is None  # search_path
    assert _as_runtime(runtime_db_url, "INSERT INTO app.consent_declines DEFAULT VALUES") is None


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE app.should_not_exist (id int)",
        "CREATE TABLE agent.should_not_exist (id int)",
        "DELETE FROM app.intake_turns",
        "DELETE FROM agent.checkpoints",
        "UPDATE app.audit_log SET action = 'x'",
        "DROP TABLE app.settings",
    ],
)
def test_runtime_role_has_no_ddl_and_no_delete(runtime_db_url: str, sql: str) -> None:
    assert _as_runtime(runtime_db_url, sql) is not None
