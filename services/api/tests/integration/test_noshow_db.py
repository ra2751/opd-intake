"""No-show marking job, model registry, scoring and the manager API (T10), on the test database.

Every scenario runs in one transaction that is rolled back, so the seeded data never changes.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.session import make_engine
from app.his_sim import repo
from app.jobs.mark_no_shows import mark_no_shows
from app.main import create_app
from app.ml import store
from app.ml.model import RULES_VERSION, NoShowModel, RulesScorer

SLOT = datetime(2031, 3, 4, 4, 30, tzinfo=UTC)  # 10:00 IST, outside the seeded window
DAY = date(2031, 3, 4)


def _in_rollback(
    test_database_url: str, body: Callable[[AsyncConnection], Awaitable[None]]
) -> None:
    async def go() -> None:
        engine = make_engine(test_database_url)
        try:
            async with engine.connect() as conn:
                tx = await conn.begin()
                try:
                    await body(conn)
                finally:
                    await tx.rollback()
        finally:
            await engine.dispose()

    asyncio.run(go())


async def _patient(conn: AsyncConnection, band: str = "near", age: int = 40) -> UUID:
    phone = f"+917{uuid.uuid4().int % 1_000_000_000:09d}"
    value = (
        await conn.execute(
            text(
                "INSERT INTO his.patients (phone, name, age, sex, distance_band) "
                "VALUES (:ph, 'Test Patient', :age, 'female', :b) RETURNING id"
            ),
            {"ph": phone, "age": age, "b": band},
        )
    ).scalar_one()
    return UUID(str(value))


async def _appointment(
    conn: AsyncConnection,
    patient: UUID,
    start: datetime,
    status: str = "booked",
    *,
    booked_at: datetime | None = None,
    reminder: bool = False,
) -> UUID:
    prac = (
        await conn.execute(
            text(
                "INSERT INTO his.practitioners (department_id, name) "
                "SELECT id, 'Test Doctor' FROM his.departments WHERE code = 'ORTHO' RETURNING id"
            )
        )
    ).scalar_one()
    slot = (
        await conn.execute(
            text(
                "INSERT INTO his.slots (practitioner_id, start_at, end_at) "
                "VALUES (:p, :s, :e) RETURNING id"
            ),
            {"p": prac, "s": start, "e": start + timedelta(minutes=10)},
        )
    ).scalar_one()
    value = (
        await conn.execute(
            text(
                "INSERT INTO his.appointments (slot_id, patient_id, status, channel, booked_at, "
                "slot_start, reminder_sent) VALUES (:sl, :p, :st, 'pre_booked', :b, :s, :r) "
                "RETURNING id"
            ),
            {
                "sl": slot,
                "p": patient,
                "st": status,
                "b": booked_at or start - timedelta(days=3),
                "s": start,
                "r": reminder,
            },  # fmt: skip
        )
    ).scalar_one()
    return UUID(str(value))


async def _status(conn: AsyncConnection, appointment: UUID) -> dict[str, Any]:
    row = (
        (
            await conn.execute(
                text("SELECT status, arrived_at FROM his.appointments WHERE id = :id"),
                {"id": appointment},
            )
        )
        .mappings()
        .one()
    )
    return dict(row)


# ---- no-show marking job ----


def test_on_time_arrival_is_never_marked(test_database_url: str) -> None:
    async def body(conn: AsyncConnection) -> None:
        appt = await _appointment(conn, await _patient(conn), SLOT)
        await repo.set_appointment_status(conn, appt, "arrived")  # check-in
        marked = await mark_no_shows(conn, SLOT + timedelta(hours=2), 30)
        state = await _status(conn, appt)
        assert str(appt) not in {m.appointment_id for m in marked}
        assert state["status"] == "arrived" and state["arrived_at"] is not None

    _in_rollback(test_database_url, body)


def test_late_within_grace_stays_booked_then_checks_in(test_database_url: str) -> None:
    async def body(conn: AsyncConnection) -> None:
        appt = await _appointment(conn, await _patient(conn), SLOT)
        marked = await mark_no_shows(conn, SLOT + timedelta(minutes=20), 30)  # job runs at +20
        assert str(appt) not in {m.appointment_id for m in marked}
        assert (await _status(conn, appt))["status"] == "booked"
        await repo.set_appointment_status(conn, appt, "arrived")  # arrives at +25
        await mark_no_shows(conn, SLOT + timedelta(minutes=45), 30)
        assert (await _status(conn, appt))["status"] == "arrived"

    _in_rollback(test_database_url, body)


def test_cancelled_is_never_marked(test_database_url: str) -> None:
    async def body(conn: AsyncConnection) -> None:
        appt = await _appointment(conn, await _patient(conn), SLOT, "cancelled")
        await mark_no_shows(conn, SLOT + timedelta(hours=2), 30)
        assert (await _status(conn, appt))["status"] == "cancelled"

    _in_rollback(test_database_url, body)


def test_never_came_is_marked_after_grace_and_audited(test_database_url: str) -> None:
    async def body(conn: AsyncConnection) -> None:
        appt = await _appointment(conn, await _patient(conn), SLOT)
        assert str(appt) not in {
            m.appointment_id for m in await mark_no_shows(conn, SLOT + timedelta(minutes=30), 30)
        }  # exactly at the grace limit: not yet
        marked = await mark_no_shows(conn, SLOT + timedelta(minutes=31), 30)
        assert str(appt) in {m.appointment_id for m in marked}
        assert (await _status(conn, appt))["status"] == "no_show"
        audit = (
            (
                await conn.execute(
                    text(
                        "SELECT actor_id, role, before, after FROM app.audit_log "
                        "WHERE action = 'auto_no_show' AND entity_id = :id"
                    ),
                    {"id": str(appt)},
                )
            )
            .mappings()
            .one()
        )
        assert audit["actor_id"] == "noshow_job" and audit["role"] == "system"
        assert audit["before"] == {"status": "booked"}
        assert audit["after"]["status"] == "no_show" and audit["after"]["grace_minutes"] == 30

    _in_rollback(test_database_url, body)


def test_grace_period_is_configurable(test_database_url: str) -> None:
    async def body(conn: AsyncConnection) -> None:
        appt = await _appointment(conn, await _patient(conn), SLOT)
        await mark_no_shows(conn, SLOT + timedelta(minutes=45), 60)
        assert (await _status(conn, appt))["status"] == "booked"
        await mark_no_shows(conn, SLOT + timedelta(minutes=61), 60)
        assert (await _status(conn, appt))["status"] == "no_show"

    _in_rollback(test_database_url, body)


# ---- model registry and release gate ----

MODEL = NoShowModel(
    version="noshow-lr-test-0001",
    intercept=-3.0,
    weights={"lead_days": 0.03, "prior_no_shows": 0.6, "no_reminder": 1.1, "walk_in": -0.05,
             "monday": 0.1, "saturday": 0.3, "distance_mid": 0.1, "distance_far": 0.5},
    means={"lead_days": 5.0, "prior_no_shows": 0.2, "no_reminder": 0.4, "walk_in": 0.2,
           "monday": 0.17, "saturday": 0.17, "distance_mid": 0.4, "distance_far": 0.25},
)  # fmt: skip


async def _register(conn: AsyncConnection, version: str, passed: bool) -> None:
    await store.insert_model(
        conn, version=version, data_cutoff=DAY, train_rows=1, test_rows=1,
        params=MODEL.to_params(), metrics={}, gate={"passed": passed}, passed=passed,
    )  # fmt: skip


def test_a_model_that_failed_the_gate_is_never_used(test_database_url: str) -> None:
    async def body(conn: AsyncConnection) -> None:
        await conn.execute(text("UPDATE app.noshow_models SET active = false WHERE active"))
        await _register(conn, "noshow-lr-test-fail", passed=False)
        assert await store.activate(conn, "noshow-lr-test-fail", "tester") is False
        scorer = await store.active_scorer(conn)
        assert scorer.version == RULES_VERSION  # falls back to the simple rules
        actions = (
            (
                await conn.execute(
                    text("SELECT action FROM app.audit_log WHERE entity_id = 'noshow-lr-test-fail'")
                )
            )
            .scalars()
            .all()
        )
        assert "noshow_model_rejected" in actions
        with pytest.raises(Exception, match="check"):  # database backstop: active needs passed
            async with conn.begin_nested():
                await conn.execute(
                    text(
                        "UPDATE app.noshow_models SET active = true "
                        "WHERE version = 'noshow-lr-test-fail'"
                    )  # fmt: skip
                )

    _in_rollback(test_database_url, body)


def test_a_model_that_passed_is_switched_in_and_audited(test_database_url: str) -> None:
    async def body(conn: AsyncConnection) -> None:
        await _register(conn, MODEL.version, passed=True)
        assert await store.activate(conn, MODEL.version, "tester") is True
        scorer = await store.active_scorer(conn)
        assert scorer.version == MODEL.version and isinstance(scorer, NoShowModel)
        assert await store.active_version(conn) == MODEL.version
        count = (
            await conn.execute(text("SELECT count(*) FROM app.noshow_models WHERE active"))
        ).scalar_one()
        assert count == 1
        audit = (
            await conn.execute(
                text(
                    "SELECT after FROM app.audit_log WHERE action = 'noshow_model_activated' "
                    "AND entity_id = :v"
                ),  # fmt: skip
                {"v": MODEL.version},
            )
        ).scalar_one()
        assert audit == {"version": MODEL.version}

    _in_rollback(test_database_url, body)


# ---- scoring and the high-risk list ----


def test_scores_are_stored_with_version_and_top_reasons(test_database_url: str) -> None:
    async def body(conn: AsyncConnection) -> None:
        patient = await _patient(conn, band="far")
        for months in (3, 2):  # two earlier no-shows
            await _appointment(conn, patient, SLOT - timedelta(days=30 * months), "no_show")
        risky = await _appointment(
            conn, patient, SLOT, booked_at=SLOT - timedelta(days=20), reminder=False
        )
        calm = await _appointment(
            conn, await _patient(conn, age=70), SLOT + timedelta(hours=1), reminder=True
        )
        assert await store.score_day(conn, DAY, RulesScorer(), "tester") == 2
        stored = (
            (
                await conn.execute(
                    text(
                        "SELECT noshow_risk, noshow_model_version, noshow_reasons "
                        "FROM his.appointments WHERE id = :id"
                    ),  # fmt: skip
                    {"id": risky},
                )
            )
            .mappings()
            .one()
        )
        assert stored["noshow_model_version"] == RULES_VERSION and stored["noshow_risk"] == 1.0
        listing = await store.high_risk_appointments(conn, DAY)
        assert listing["booked"] == 2 and listing["unscored"] == 0
        [item] = listing["high_risk"]
        assert item["appointment_id"] == str(risky) and item["model_version"] == RULES_VERSION
        assert item["reasons"] == ["missed twice before", "booked 20 days ahead",
                                   "no reminder sent yet"]  # fmt: skip
        assert item["suggestion"].startswith("Send a reminder")
        assert str(calm) not in {i["appointment_id"] for i in listing["high_risk"]}
        assert "never to deny" in listing["note"]

    _in_rollback(test_database_url, body)


# ---- manager API: roles ----


def test_manager_api_refuses_without_sign_in_and_for_other_roles(migrated_test_db: str) -> None:
    with TestClient(create_app(database_url=migrated_test_db)) as client:
        assert client.get("/api/manager/noshow/high-risk").status_code == 401
    with TestClient(create_app(database_url=migrated_test_db, dev_auth=True)) as client:
        assert client.get("/api/manager/noshow/high-risk").status_code == 401
        doctor = {"X-Actor-Id": "d1", "X-Actor-Role": "doctor"}
        assert client.get("/api/manager/noshow/high-risk", headers=doctor).status_code == 403
        manager = {"X-Actor-Id": "m1", "X-Actor-Role": "manager"}
        reply = client.get("/api/manager/noshow/high-risk?date=2031-01-01", headers=manager)
        assert reply.status_code == 200
        assert reply.json()["date"] == "2031-01-01" and reply.json()["high_risk"] == []
        scored = client.post("/api/manager/noshow/score?date=2031-01-01", headers=manager)
        assert scored.status_code == 200 and scored.json()["scored"] == 0
