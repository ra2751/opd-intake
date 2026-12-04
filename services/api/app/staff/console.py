"""Front-desk console and doctor view (T12): reads and staff actions.

Everything here leaves out test sessions (`intake_sessions.is_test`: eval suite, demo script,
tests). Every staff action writes app.audit_log in the same transaction (app/learning/queue.py
`audit`). A staff override is what the learning queue reads as "staff changed the clinic".

The days are hospital days (Asia/Kolkata).
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from typing import Any, Final
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent.schemas import DANGER_SCREEN_QUESTION, NONE_OF_THESE
from app.auth.roles import Actor
from app.learning.queue import LearningError, audit
from app.llm.redaction import KnownPII, redact
from app.safety.rules import UNSURE_SIGN_ID, RedFlagRules

IST: Final[ZoneInfo] = ZoneInfo("Asia/Kolkata")
LIVE_STATUSES: Final[tuple[str, ...]] = ("awaiting_confirmation", "booked", "emergency")
DECIDABLE: Final[tuple[str, ...]] = ("awaiting_confirmation", "booked")
ROLE_WORDS: Final[dict[str, str]] = {
    "front_desk": "front desk",
    "doctor": "doctor",
    "manager": "manager",
    "admin": "admin",
}
UNSURE_LABEL: Final[str] = "Unsure on a danger sign"


# A session's appointment: same slot, same patient, booked after the session began. The slot alone
# is not enough: a slot freed by a cancellation (or a re-seeded demo day) can be booked again by a
# later session, and the older session must not take over the new booking.
SESSION_APPOINTMENT: Final[str] = (
    "a.slot_id = s.slot_id AND a.patient_id::text = s.patient_ref AND a.booked_at >= s.created_at"
)


def ist_today() -> date:
    return datetime.now(IST).date()


def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=IST)
    return start, start + timedelta(days=1)


def who(actor: Actor) -> str:
    return f"{actor.email or actor.id} ({ROLE_WORDS[actor.role]})"


def _flag(rules: RedFlagRules, rule_id: str) -> dict[str, str]:
    if rule_id == UNSURE_SIGN_ID:
        return {"level": "urgent", "label": UNSURE_LABEL}
    rule = next((r for r in rules.rules if r.id == rule_id), None)
    if rule is None:  # a rule retired since the alert: still shown, as an emergency
        return {"level": "emergency", "label": rule_id}
    return {"level": rule.level, "label": rule.description}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


# ---- the live queue and alerts ----


async def live_queue(
    conn: AsyncConnection, rules: RedFlagRules, names: dict[str, str], day: date
) -> dict[str, Any]:
    start, end = day_bounds(day)
    rows = (
        await conn.execute(
            text(
                "SELECT s.id, s.created_at, s.status, s.token_no, s.suggested_target, "
                "s.confidence, s.final_target, s.decision, s.decided_by, s.override_reason, "
                "s.needs_review, s.review_reason, sl.start_at, pr.name AS practitioner, "
                "a.id AS appointment_id, a.status AS appointment_status "
                "FROM app.intake_sessions s "
                "LEFT JOIN his.slots sl ON sl.id = s.slot_id "
                "LEFT JOIN his.practitioners pr ON pr.id = sl.practitioner_id "
                f"LEFT JOIN his.appointments a ON {SESSION_APPOINTMENT} "
                "AND a.status <> 'cancelled' "
                "WHERE NOT s.is_test AND s.status = ANY(:st) "
                "AND s.created_at >= :a AND s.created_at < :b "
                "ORDER BY s.created_at DESC"
            ),
            {"st": list(LIVE_STATUSES), "a": start, "b": end},
        )
    ).mappings()
    sessions = [dict(r) for r in rows]
    ids = [r["id"] for r in sessions]
    events: dict[Any, list[dict[str, Any]]] = {}
    alerts: list[dict[str, Any]] = []
    if ids:
        found = await conn.execute(
            text(
                "SELECT id, session_id, rule_id, alerted_at, false_alarm FROM app.red_flag_events "
                "WHERE session_id = ANY(:ids) ORDER BY alerted_at DESC, id DESC"
            ),
            {"ids": ids},
        )
        tokens = {r["id"]: r["token_no"] for r in sessions}
        for e in found.mappings():
            flag = {
                "event_id": int(e["id"]),
                "rule_id": e["rule_id"],
                "false_alarm": bool(e["false_alarm"]),
            } | _flag(rules, e["rule_id"])
            events.setdefault(e["session_id"], []).append(flag)
            if not e["false_alarm"]:
                alerts.append(
                    flag
                    | {
                        "session_id": str(e["session_id"]),
                        "token_no": tokens.get(e["session_id"]),
                        "alerted_at": e["alerted_at"].isoformat(),
                    }
                )
    alerts.sort(key=lambda a: (a["level"] != "emergency", a["alerted_at"]), reverse=False)
    items = []
    for r in sessions:
        items.append(
            {
                "session_id": str(r["id"]),
                "created_at": r["created_at"].isoformat(),
                "status": r["status"],
                "token_no": r["token_no"],
                "suggested_target": r["suggested_target"],
                "suggested_name": names.get(r["suggested_target"] or ""),
                "confidence": r["confidence"],
                "final_target": r["final_target"],
                "final_name": names.get(r["final_target"] or ""),
                "decision": r["decision"],
                "decided_by": r["decided_by"],
                "override_reason": r["override_reason"],
                "needs_review": bool(r["needs_review"]),
                "review_reason": r["review_reason"],
                "slot": {"start": _iso(r["start_at"]), "practitioner_name": r["practitioner"]}
                if r["start_at"]
                else None,
                "appointment": {"id": str(r["appointment_id"]), "status": r["appointment_status"]}
                if r["appointment_id"]
                else None,
                "flags": events.get(r["id"], []),
            }
        )
    return {"date": day.isoformat(), "items": items, "alerts": alerts}


async def no_shows(conn: AsyncConnection, names: dict[str, str], day: date) -> list[dict[str, Any]]:
    """Today's appointments the no-show job marked, so staff can undo one for a late arrival."""
    start, end = day_bounds(day)
    rows = await conn.execute(
        text(
            "SELECT a.id, a.slot_start, pr.name AS practitioner, d.code, p.name AS patient, "
            "s.token_no FROM his.appointments a "
            "JOIN his.slots sl ON sl.id = a.slot_id "
            "JOIN his.practitioners pr ON pr.id = sl.practitioner_id "
            "JOIN his.departments d ON d.id = pr.department_id "
            "JOIN his.patients p ON p.id = a.patient_id "
            "LEFT JOIN LATERAL (SELECT s.token_no, s.is_test FROM app.intake_sessions s "
            f"   WHERE {SESSION_APPOINTMENT} ORDER BY s.created_at DESC LIMIT 1) s ON true "
            "WHERE a.status = 'no_show' AND a.slot_start >= :a AND a.slot_start < :b "
            "AND s.is_test IS NOT TRUE "
            "ORDER BY a.slot_start"
        ),
        {"a": start, "b": end},
    )
    return [
        {
            "appointment_id": str(r["id"]),
            "slot_start": r["slot_start"].isoformat(),
            "practitioner_name": r["practitioner"],
            "target": r["code"],
            "target_name": names.get(r["code"], r["code"]),
            "patient_name": r["patient"],
            "token_no": r["token_no"],
        }
        for r in rows.mappings()
    ]


# ---- staff actions (audited) ----


async def decide(
    conn: AsyncConnection,
    session_id: UUID,
    actor: Actor,
    action: str,
    target: str | None,
    reason: str | None,
) -> dict[str, Any]:
    """Accept the suggested clinic, or override it with a reason (CLAUDE.md §2 rule 3). The
    reason is PII-redacted (it feeds the learning queue). One decision per session."""
    row = (
        (
            await conn.execute(
                text(
                    "SELECT s.status, s.suggested_target, s.final_target, s.decision, s.is_test, "
                    "s.slot_id, p.name FROM app.intake_sessions s "
                    "LEFT JOIN his.patients p ON p.id::text = s.patient_ref "
                    "WHERE s.id = :s FOR UPDATE OF s"
                ),
                {"s": session_id},
            )
        )
        .mappings()
        .first()
    )
    if row is None or row["is_test"]:
        raise LearningError(404, "Session not found.")
    if row["status"] not in DECIDABLE or row["suggested_target"] is None:
        raise LearningError(409, "This session has no suggested clinic to confirm.")
    if row["decision"] is not None:
        raise LearningError(409, "A decision was already made for this session.")
    suggested = str(row["suggested_target"])
    if action == "accept":
        final, clean = suggested, None
    else:
        if target is None or target == suggested:
            raise LearningError(422, "Choose a different clinic to override.")
        if not reason or len(reason.strip()) < 3:
            raise LearningError(422, "Please give a reason for the change.")
        final, clean = target, redact(reason.strip(), KnownPII(name=row["name"])).text
    decision = "accepted" if action == "accept" else "overridden"
    by = who(actor)
    await conn.execute(
        text(
            "UPDATE app.intake_sessions SET final_target = :f, decision = :d, decided_by = :by, "
            "override_reason = :r, doctor_card = CASE WHEN doctor_card IS NULL THEN NULL ELSE "
            "doctor_card || jsonb_build_object('routed_target', CAST(:f AS text), "
            "'confirmed_by', CAST(:by AS text)) END WHERE id = :s"
        ),
        {"f": final, "d": decision, "by": by, "r": clean, "s": session_id},
    )
    await audit(
        conn, actor, f"staff_{action}", "intake_session", str(session_id),
        {"suggested_target": suggested, "final_target": row["final_target"], "decision": None},
        {"final_target": final, "decision": decision, "reason": clean, "decided_by": by},
    )  # fmt: skip
    return {
        "session_id": str(session_id),
        "decision": decision,
        "final_target": final,
        "override_reason": clean,
        "decided_by": by,
        "slot_id": str(row["slot_id"]) if row["slot_id"] else None,
    }


async def record_rebooking(
    conn: AsyncConnection,
    session_id: UUID,
    actor: Actor,
    old_slot: str | None,
    new_slot: dict[str, Any] | None,
) -> None:
    """After an override: the new clinic's slot (booked over HTTP by the router), or a flag for
    staff to give a time when the new clinic had none free."""
    if new_slot is not None:
        await conn.execute(
            text("UPDATE app.intake_sessions SET slot_id = CAST(:n AS uuid) WHERE id = :s"),
            {"n": new_slot["id"], "s": session_id},
        )
    else:
        await conn.execute(
            text(
                "UPDATE app.intake_sessions SET needs_review = true, review_reason = "
                "concat_ws('; ', review_reason, 'clinic changed: staff to assign a time') "
                "WHERE id = :s"
            ),
            {"s": session_id},
        )
    await audit(
        conn, actor, "staff_rebook", "intake_session", str(session_id),
        {"slot_id": old_slot}, {"slot_id": new_slot["id"] if new_slot else None,
                                "slot": new_slot},
    )  # fmt: skip


async def undo_no_show(
    conn: AsyncConnection, appointment_id: UUID, actor: Actor, reason: str
) -> dict[str, Any]:
    """A late arrival: no_show -> arrived, with the arrival time and a reason (audited)."""
    row = (
        (
            await conn.execute(
                text(
                    "UPDATE his.appointments SET status = 'arrived', arrived_at = now() "
                    "WHERE id = :a AND status = 'no_show' RETURNING id, arrived_at"
                ),
                {"a": appointment_id},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        exists = (
            await conn.execute(
                text("SELECT status FROM his.appointments WHERE id = :a"), {"a": appointment_id}
            )
        ).first()
        if exists is None:
            raise LearningError(404, "Appointment not found.")
        raise LearningError(409, "This appointment is not marked as a no-show.")
    after = {"status": "arrived", "arrived_at": row["arrived_at"].isoformat(), "reason": reason}
    await audit(
        conn, actor, "undo_no_show", "appointment", str(appointment_id),
        {"status": "no_show"}, after,
    )  # fmt: skip
    return {"appointment_id": str(appointment_id)} | after


# ---- the doctor's next patient ----


def _ticked(card: dict[str, Any]) -> list[str]:
    for item in card.get("answers") or []:
        if item.get("question") == DANGER_SCREEN_QUESTION:
            answer = str(item.get("answer") or "")
            return [] if answer == NONE_OF_THESE else [a.strip() for a in answer.split(";")]
    return []


def _confirmed(row: Any) -> str:
    if row["decision"] == "accepted":
        return f"Clinic confirmed by {row['decided_by']}"
    if row["decision"] == "overridden":
        return f"Clinic changed by {row['decided_by']}: {row['override_reason']}"
    return "Not yet confirmed by staff"


async def doctor_next(
    conn: AsyncConnection, names: dict[str, str], day: date, target: str | None = None
) -> dict[str, Any]:
    """The next booked patient today who has no doctor feedback yet, by slot time."""
    start, end = day_bounds(day)
    where = (
        "NOT s.is_test AND s.status = 'booked' AND s.doctor_card IS NOT NULL "
        "AND s.created_at >= :a AND s.created_at < :b "
        "AND (a.status IS NULL OR a.status IN ('booked', 'arrived')) "
        "AND NOT EXISTS (SELECT 1 FROM app.doctor_feedback f WHERE f.session_id = s.id) "
        "AND (CAST(:t AS text) IS NULL OR COALESCE(s.final_target, s.suggested_target) = :t)"
    )
    joins = (
        "FROM app.intake_sessions s LEFT JOIN his.slots sl ON sl.id = s.slot_id "
        "LEFT JOIN his.practitioners pr ON pr.id = sl.practitioner_id "
        f"LEFT JOIN his.appointments a ON {SESSION_APPOINTMENT} AND a.status <> 'cancelled' "
    )
    params = {"a": start, "b": end, "t": target}
    waiting = (
        await conn.execute(text(f"SELECT count(*) {joins} WHERE {where}"), params)
    ).scalar_one()
    row = (
        (
            await conn.execute(
                text(
                    "SELECT s.id, s.token_no, s.doctor_card, s.suggested_target, s.final_target, "
                    "s.decision, s.decided_by, s.override_reason, sl.start_at, "
                    f"pr.name AS practitioner {joins} WHERE {where} "
                    "ORDER BY sl.start_at NULLS LAST, s.created_at LIMIT 1"
                ),
                params,
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return {"waiting": 0, "patient": None}
    card = (
        row["doctor_card"]
        if isinstance(row["doctor_card"], dict)
        else json.loads(row["doctor_card"])
    )
    clinic = row["final_target"] or row["suggested_target"]
    answers = [a for a in card.get("answers") or [] if a.get("question") != DANGER_SCREEN_QUESTION]
    return {
        "waiting": int(waiting),
        "patient": {
            "session_id": str(row["id"]),
            "token_no": row["token_no"],
            "slot_start": _iso(row["start_at"]),
            "practitioner_name": row["practitioner"],
            "clinic": clinic,
            "clinic_name": names.get(clinic, clinic),
            "chief_complaint": card.get("chief_complaint"),
            "duration": card.get("duration"),
            "answers": answers,
            "danger_signs_ticked": _ticked(card),
            "red_flag_result": card.get("red_flag_result"),
            "confirmed_by": _confirmed(row),
        },
    }
