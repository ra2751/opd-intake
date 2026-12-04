"""Database side of the no-show model: history, model registry, scoring, high-risk list (T10).

Demo compromise (as in CLAUDE.md §4): this batch code reads the simulated HIS tables directly.
In production it would read a HIS data export. The kiosk agent still reaches the HIS only over
HTTP. Every write here also writes app.audit_log.
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.ml.features import IST, AppointmentRow, build_examples
from app.ml.model import RULES_VERSION, NoShowModel, RulesScorer, Score, Scorer, suggestion

_ROW_COLUMNS = (
    "a.id, a.patient_id, a.status, a.channel, a.booked_at, a.slot_start, a.reminder_sent, "
    "p.age, p.distance_band"
)


def _row(m: Any) -> AppointmentRow:
    return AppointmentRow(
        id=str(m["id"]),
        patient_id=str(m["patient_id"]),
        status=m["status"],
        channel=m["channel"],
        booked_at=m["booked_at"],
        slot_start=m["slot_start"],
        reminder_sent=bool(m["reminder_sent"]),
        age=m["age"],
        distance_band=m["distance_band"],
    )


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(0, 0), tzinfo=IST)
    return start, start + timedelta(days=1)


async def load_history(conn: AsyncConnection, before: date) -> list[AppointmentRow]:
    """Every appointment whose slot started before `before` (Asia/Kolkata midnight)."""
    start, _ = day_bounds(before)
    result = await conn.execute(
        text(
            f"SELECT {_ROW_COLUMNS} FROM his.appointments a "
            "JOIN his.patients p ON p.id = a.patient_id WHERE a.slot_start < :before"
        ),
        {"before": start},
    )
    return [_row(m) for m in result.mappings()]


# ---- model registry ----


async def insert_model(
    conn: AsyncConnection,
    *,
    version: str,
    data_cutoff: date,
    train_rows: int,
    test_rows: int,
    params: dict[str, Any],
    metrics: dict[str, Any],
    gate: dict[str, Any],
    passed: bool,
) -> None:
    await conn.execute(
        text(
            "INSERT INTO app.noshow_models (version, data_cutoff, train_rows, test_rows, params, "
            "metrics, gate, passed_gate) VALUES (:v, :c, :tr, :te, CAST(:p AS jsonb), "
            "CAST(:m AS jsonb), CAST(:g AS jsonb), :ok) ON CONFLICT (version) DO NOTHING"
        ),
        {
            "v": version,
            "c": data_cutoff,
            "tr": train_rows,
            "te": test_rows,
            "p": json.dumps(params),
            "m": json.dumps(metrics),
            "g": json.dumps(gate),
            "ok": passed,
        },
    )


async def active_version(conn: AsyncConnection) -> str | None:
    value = (
        await conn.execute(text("SELECT version FROM app.noshow_models WHERE active"))
    ).scalar()
    return str(value) if value is not None else None


async def activate(conn: AsyncConnection, version: str, actor_id: str) -> bool:
    """Make `version` the active model, only if it passed the gate. Audited. False if refused."""
    row = (
        (
            await conn.execute(
                text("SELECT passed_gate FROM app.noshow_models WHERE version = :v FOR UPDATE"),
                {"v": version},
            )
        )
        .mappings()
        .first()
    )
    if row is None or not row["passed_gate"]:
        await audit(conn, actor_id, "noshow_model_rejected", version, None, {"version": version})
        return False
    before = await active_version(conn)
    await conn.execute(text("UPDATE app.noshow_models SET active = false WHERE active"))
    await conn.execute(
        text("UPDATE app.noshow_models SET active = true, activated_at = now() WHERE version = :v"),
        {"v": version},
    )
    await audit(
        conn, actor_id, "noshow_model_activated", version, {"version": before}, {"version": version}
    )
    return True


async def active_scorer(conn: AsyncConnection) -> Scorer:
    """The active model if one passed the release gate; otherwise the simple rules."""
    row = (
        (
            await conn.execute(
                text("SELECT version, params FROM app.noshow_models WHERE active AND passed_gate")
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return RulesScorer()
    return NoShowModel.from_params(row["version"], row["params"])


async def audit(
    conn: AsyncConnection,
    actor_id: str,
    action: str,
    entity_id: str | None,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    *,
    entity: str = "noshow_model",
    role: str = "system",
) -> None:
    await conn.execute(
        text(
            "INSERT INTO app.audit_log (actor_id, role, action, entity, entity_id, before, after) "
            "VALUES (:a, :r, :act, :e, :id, CAST(:b AS jsonb), CAST(:af AS jsonb))"
        ),
        {
            "a": actor_id,
            "r": role,
            "act": action,
            "e": entity,
            "id": entity_id,
            "b": json.dumps(before) if before is not None else None,
            "af": json.dumps(after) if after is not None else None,
        },
    )


# ---- scoring ----


async def score_day(
    conn: AsyncConnection, day: date, scorer: Scorer, actor_id: str, role: str = "system"
) -> int:
    """Score every still-booked appointment on `day` and store risk, version and reasons."""
    start, end = day_bounds(day)
    booked = [
        _row(m)
        for m in (
            await conn.execute(
                text(
                    f"SELECT {_ROW_COLUMNS} FROM his.appointments a "
                    "JOIN his.patients p ON p.id = a.patient_id "
                    "WHERE a.status = 'booked' AND a.slot_start >= :s AND a.slot_start < :e"
                ),
                {"s": start, "e": end},
            )
        ).mappings()
    ]
    if not booked:
        return 0
    history = [
        _row(m)
        for m in (
            await conn.execute(
                text(
                    f"SELECT {_ROW_COLUMNS} FROM his.appointments a "
                    "JOIN his.patients p ON p.id = a.patient_id "
                    "WHERE a.patient_id = ANY(:pids) AND a.slot_start < :s"
                ),
                {"pids": [r.patient_id for r in booked], "s": start},
            )
        ).mappings()
    ]
    for example in build_examples(history, booked):
        s = scorer.score(example.features, example.prior_no_shows_raw)
        await conn.execute(
            text(
                "UPDATE his.appointments SET noshow_risk = :r, noshow_model_version = :v, "
                "noshow_reasons = CAST(:reasons AS jsonb), noshow_scored_at = now() "
                "WHERE id = CAST(:id AS uuid)"
            ),
            {"r": s.risk, "v": s.version, "reasons": json.dumps(_stored(s)), "id": example.row.id},
        )
    await audit(
        conn,
        actor_id,
        "noshow_scored",
        day.isoformat(),
        None,
        {"day": day.isoformat(), "appointments": len(booked), "version": scorer.version},
        entity="appointment_day",
        role=role,
    )
    return len(booked)


def _stored(s: Score) -> dict[str, Any]:
    return {"reasons": s.reasons, "high_risk": s.high_risk, "method": s.method}


RULES_MESSAGE_FAILED = "Model failed its release gate – simple rules in use"
RULES_MESSAGE_NONE = "No model trained yet – simple rules in use"


async def scorer_status(conn: AsyncConnection) -> dict[str, Any]:
    """Which scorer is in use and why: the active model, or the simple rules because the latest
    trained model failed its release gate (or none was trained)."""
    active = (
        (
            await conn.execute(
                text("SELECT version FROM app.noshow_models WHERE active AND passed_gate")
            )
        )
        .mappings()
        .first()
    )
    latest = (
        (
            await conn.execute(
                text(
                    "SELECT version, passed_gate, trained_at FROM app.noshow_models "
                    "ORDER BY trained_at DESC LIMIT 1"
                )
            )
        )
        .mappings()
        .first()
    )
    latest_info = (
        {"version": latest["version"], "passed_gate": latest["passed_gate"],
         "trained_at": latest["trained_at"].isoformat()}
        if latest else None
    )  # fmt: skip
    if active is not None:
        return {"method": "model", "version": active["version"], "message": None,
                "latest_model": latest_info}  # fmt: skip
    return {
        "method": "rules",
        "version": RULES_VERSION,
        "message": RULES_MESSAGE_FAILED if latest is not None else RULES_MESSAGE_NONE,
        "latest_model": latest_info,
    }


async def high_risk_appointments(conn: AsyncConnection, day: date) -> dict[str, Any]:
    """Booked appointments on `day` that were scored high risk, highest first, with reasons."""
    start, end = day_bounds(day)
    rows = (
        await conn.execute(
            text(
                "SELECT a.id, a.slot_start, a.reminder_sent, a.noshow_risk, "
                "a.noshow_model_version, a.noshow_reasons, a.noshow_scored_at, "
                "p.name AS patient_name, d.code AS target, pr.name AS practitioner "
                "FROM his.appointments a "
                "JOIN his.patients p ON p.id = a.patient_id "
                "JOIN his.slots s ON s.id = a.slot_id "
                "JOIN his.practitioners pr ON pr.id = s.practitioner_id "
                "JOIN his.departments d ON d.id = pr.department_id "
                "WHERE a.status = 'booked' AND a.slot_start >= :s AND a.slot_start < :e "
                "ORDER BY a.noshow_risk DESC NULLS LAST, a.slot_start"
            ),
            {"s": start, "e": end},
        )
    ).mappings()
    items, unscored, booked = [], 0, 0
    for m in rows:
        booked += 1
        stored = m["noshow_reasons"]
        if stored is None:
            unscored += 1
            continue
        if not stored.get("high_risk"):
            continue
        items.append(
            {
                "appointment_id": str(m["id"]),
                "slot_start": m["slot_start"].astimezone(IST).isoformat(),
                "target": m["target"],
                "practitioner": m["practitioner"],
                "patient_name": m["patient_name"],
                "risk": m["noshow_risk"],
                "method": stored.get("method"),
                "model_version": m["noshow_model_version"],
                "reasons": stored.get("reasons", [])[:3],
                "reminder_sent": m["reminder_sent"],
                "suggestion": suggestion(bool(m["reminder_sent"])),
                "scored_at": m["noshow_scored_at"].isoformat(),
            }
        )
    return {
        "date": day.isoformat(),
        "booked": booked,
        "unscored": unscored,
        "high_risk": items,
        "note": "Used only to add reminders, never to deny or move care. No overbooking.",
        "scorer": await scorer_status(conn),
    }
