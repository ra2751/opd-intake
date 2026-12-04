"""`make demo-day` (app/demo_day.py): a realistic morning on the local database.

It clears every intake session first, so it removes what it made at the end too.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from app.agent.schemas import TARGETS as CLINICS
from app.agent.schemas import DoctorCard
from app.config import PRIMARY_MODEL
from app.db.session import make_engine
from app.demo_day import (
    HISTORY_DAYS,
    HISTORY_PEOPLE,
    HISTORY_PREFIX,
    MORNING,
    NotLocal,
    _refuse_unless_local,
    clear_sessions,
    demo_day,
)
from app.questions.bank import load_bank
from app.safety.rules import load_rules
from app.staff import console
from app.staff.kiosks import kiosk_locations

pytestmark = [pytest.mark.integration]
NAMES = dict(load_bank().targets)


async def _seed_and_read(url: str, now: datetime) -> dict[str, Any]:
    made = await demo_day(url, now)
    engine = make_engine(url)
    try:
        async with engine.begin() as conn:
            day = now.astimezone(console.IST).date()
            live = await console.live_queue(conn, load_rules(), NAMES, day, kiosk_locations())
            ortho = await console.doctor_next(conn, NAMES, day, "ORTHO")
            rows = (
                await conn.execute(
                    text(
                        "SELECT s.status, s.is_test, s.decision, s.doctor_card, s.seen_at, "
                        "s.called_in_at, s.simulated, "
                        "(s.created_at AT TIME ZONE 'Asia/Kolkata')::date AS day, "
                        "a.status AS appointment FROM app.intake_sessions s "
                        "LEFT JOIN his.appointments a ON a.slot_id = s.slot_id "
                        "AND a.status <> 'cancelled'"
                    )
                )
            ).mappings()
            sessions = [dict(r) for r in rows]
            feedback = (
                await conn.execute(text("SELECT count(*) FROM app.staff_feedback WHERE simulated"))
            ).scalar_one()
            scored = (
                await conn.execute(
                    text(
                        # Only the demo-day's own bookings, so a fresh database (CI) is
                        # tested the same as one with the full HIS seed.
                        "SELECT count(*) FROM his.appointments a "
                        "JOIN his.patients p ON p.id = a.patient_id "
                        "WHERE a.status = 'booked' AND a.noshow_scored_at IS NOT NULL "
                        "AND p.phone LIKE :prefix "
                        "AND (a.slot_start AT TIME ZONE 'Asia/Kolkata')::date = :d"
                    ),
                    {"d": day + timedelta(days=1), "prefix": f"{HISTORY_PREFIX}%"},
                )
            ).scalar_one()
            audit = (
                await conn.execute(
                    text("SELECT count(*) FROM app.audit_log WHERE actor_id = 'demo-day-seed'")
                )
            ).scalar_one()
            await clear_sessions(conn, [])
    finally:
        await engine.dispose()
    return {"made": made, "live": live, "ortho": ortho, "sessions": sessions, "audit": audit,
            "feedback": feedback, "scored": scored}  # fmt: skip


def test_demo_day_seeds_a_realistic_morning(migrated_test_db: str) -> None:
    now = datetime.combine(datetime.now(console.IST).date(), time(11, 30), tzinfo=console.IST)
    got = asyncio.run(_seed_and_read(migrated_test_db, now))
    everything, live = got["sessions"], got["live"]
    sessions = [s for s in everything if s["day"] == now.date()]
    assert len(got["made"]) == len(MORNING) == len(sessions) == 21
    assert {m["clinic"] for m in got["made"]} == set(CLINICS)  # all 8 clinics
    assert not any(s["is_test"] for s in sessions)  # shows in the staff pages
    assert [a["level"] for a in live["alerts"]] == ["emergency", "urgent"]  # one of each, active
    emergency = live["alerts"][0]
    assert emergency["acknowledged_at"] is None and emergency["patient"]["name"]
    assert emergency["kiosk_location"] == "Main entrance kiosk, ground floor"
    assert sum(1 for s in sessions if s["decision"] == "overridden") == 1
    assert sum(1 for s in sessions if s["appointment"] == "no_show") == 1
    assert sum(1 for i in live["items"] if i["follow_up"]) == 3
    assert sum(1 for i in live["items"] if i["low_confidence"]) == 1
    confidences = {i["confidence"] for i in live["items"] if i["confidence"] is not None}
    assert min(confidences) < 0.8 < max(confidences)  # varied
    assert any(
        "Patient wasn't sure about a danger sign – please check" in i["review_notes"]
        for i in live["items"]
    )
    seen = [s for s in sessions if s["seen_at"]]
    assert len(seen) >= 3 and all(s["seen_at"] > s["called_in_at"] for s in seen)
    for s in sessions:
        if s["doctor_card"]:
            DoctorCard.model_validate(s["doctor_card"])  # the shape the real code writes
    ortho = got["ortho"]
    assert ortho["patient"] is not None and ortho["waiting"] >= 3
    assert got["audit"] > 0  # seeded staff actions are labelled, never a real person
    # The past week, for the dashboard trends: every seeded row says it is simulated.
    days = {s["day"] for s in everything}
    assert days == {now.date() - timedelta(days=d) for d in range(HISTORY_DAYS + 1)}
    assert all(s["simulated"] for s in everything)
    assert got["feedback"] >= HISTORY_DAYS * 2
    assert got["scored"] == len(HISTORY_PEOPLE)  # tomorrow's no-show list has data


def test_demo_day_turns_the_ai_back_on_and_audits_it(migrated_test_db: str) -> None:
    """A walkthrough may leave the kill switch on or the fallback model first; a fresh demo
    morning puts both back and says so in the audit log (as the seed, never a person)."""

    async def run() -> tuple[dict[str, Any], dict[str, Any]]:
        engine = make_engine(migrated_test_db)
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE app.settings SET kill_switch = true, active_model = 'x'")
                )
            await demo_day(migrated_test_db)
            async with engine.begin() as conn:
                settings = (
                    (await conn.execute(text("SELECT kill_switch, active_model FROM app.settings")))
                    .mappings()
                    .one()
                )
                row = (
                    (
                        await conn.execute(
                            text(
                                "SELECT actor_id, before, after FROM app.audit_log "
                                "WHERE action = 'settings_reset' ORDER BY id DESC LIMIT 1"
                            )
                        )
                    )
                    .mappings()
                    .one()
                )
                await clear_sessions(conn, [])
            return dict(settings), dict(row)
        finally:
            await engine.dispose()

    settings, row = asyncio.run(run())
    assert settings == {"kill_switch": False, "active_model": PRIMARY_MODEL}
    assert row["actor_id"] == "demo-day-seed"
    assert row["before"] == {"kill_switch": True, "active_model": "x"}
    assert row["after"]["kill_switch"] is False


def test_demo_day_runs_only_on_the_local_database(monkeypatch: pytest.MonkeyPatch) -> None:
    remote = "postgresql+asyncpg://u:p@db.example.supabase.co:5432/postgres"
    assert _refuse_unless_local(remote) is not None
    with pytest.raises(NotLocal):
        asyncio.run(demo_day(remote))
    local = "postgresql+asyncpg://u:p@127.0.0.1:5433/db"
    assert _refuse_unless_local(local) is None
    monkeypatch.setenv("MIGRATE_TARGET", "supabase")
    assert _refuse_unless_local(local) is not None
