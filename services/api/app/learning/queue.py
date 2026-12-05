"""Controlled learning loop (T10b): capture, queue, human review, and the manager's panel data.

The AI never changes itself. Signals (staff overrides, doctor thumbs-down, low confidence, unsure
answers, false alarms) put a session in the learning queue; a person reviews it and records the
correct clinic. Reviewed cases can become golden test cases only after a second, named human
approval (app/learning/export.py), and nothing reaches patients without passing the eval gate.

Every write here also writes app.audit_log in the same transaction.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Final
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.roles import Actor
from app.llm.redaction import KnownPII, redact

IST: Final = ZoneInfo("Asia/Kolkata")

# Reason code -> plain words. Must match the app.learning_queue view (migration 0010).
REASONS: Final[dict[str, str]] = {
    "staff_override": "Staff changed the suggested clinic",
    "doctor_thumbs_down": "Doctor gave a thumbs-down",
    "doctor_should_be_urgent": "Doctor said it should have been urgent or emergency",
    "low_confidence": "AI confidence below 0.70",
    "not_sure_answers": "Patient answered 'Not sure' 2 or more times",
    "red_flag_false_alarm": "Staff marked a red-flag alert as a false alarm",
    "unsure_danger_sign": "Patient was unsure about a danger sign",
}
LOW_CONFIDENCE: Final[float] = 0.70
# Only a real "Not sure" counts. "Did not check" is a normal answer, not uncertainty.
NOT_SURE_ANSWER: Final[str] = "Not sure"
STATUSES: Final[tuple[str, ...]] = ("pending", "reviewed")
# A doctor's thumbs-down needs one of these (migration 0010). wrong_clinic also needs the
# correct clinic (the doctor's label); should_be_urgent puts the session first in the queue.
DOCTOR_REASONS: Final[dict[str, str]] = {
    "wrong_clinic": "Wrong clinic",
    "summary_wrong": "Summary missing or wrong info",
    "questions_not_useful": "Questions not useful",
    "should_be_urgent": "Should have been urgent or emergency",
    "other": "Other",
}


class LearningError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


async def audit(
    conn: AsyncConnection,
    actor: Actor,
    action: str,
    entity: str,
    entity_id: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    await conn.execute(
        text(
            "INSERT INTO app.audit_log (actor_id, role, action, entity, entity_id, before, after) "
            "VALUES (:a, :r, :act, :e, :id, CAST(:b AS jsonb), CAST(:af AS jsonb))"
        ),
        {
            "a": actor.id,
            "r": actor.role,
            "act": action,
            "e": entity,
            "id": entity_id,
            "b": json.dumps(before) if before is not None else None,
            "af": json.dumps(after) if after is not None else None,
        },
    )


# ---- 1. capture ----


async def record_doctor_feedback(
    conn: AsyncConnection,
    session_id: UUID,
    actor: Actor,
    thumbs_up: bool,
    reason_code: str | None = None,
    correct_target: str | None = None,
    note: str | None = None,
) -> int:
    """Save the doctor's "Right clinic?" answer. The note is PII-redacted before it is stored
    (the patient's own name too), so nothing identifying lands in the learning data."""
    if thumbs_up and (reason_code or correct_target):
        raise LearningError(422, "A thumbs-up takes no reason.")
    if not thumbs_up and reason_code not in DOCTOR_REASONS:
        raise LearningError(422, "Please choose a reason.")
    if reason_code == "wrong_clinic" and not correct_target:
        raise LearningError(422, "Please choose the correct clinic.")
    if reason_code != "wrong_clinic" and correct_target:
        raise LearningError(422, "A correct clinic goes only with 'Wrong clinic'.")
    row = (
        await conn.execute(
            text(
                "SELECT s.doctor_card, p.name FROM app.intake_sessions s "
                "LEFT JOIN his.patients p ON p.id::text = s.patient_ref WHERE s.id = :s"
            ),
            {"s": session_id},
        )
    ).first()
    if row is None:
        raise LearningError(404, "Session not found.")
    if row[0] is None:
        raise LearningError(409, "This session has no doctor card yet.")
    clean = redact(note.strip(), KnownPII(name=row[1])).text if note and note.strip() else None
    verdict = "up" if thumbs_up else "down"
    feedback_id = (
        await conn.execute(
            text(
                "INSERT INTO app.doctor_feedback (session_id, actor_id, role, right_clinic, "
                "verdict, reason_code, correct_target, reason) "
                "VALUES (:s, :a, :r, :ok, :v, :rc, :ct, :why) RETURNING id"
            ),
            {
                "s": session_id,
                "a": actor.id,
                "r": actor.role,
                "ok": reason_code != "wrong_clinic",
                "v": verdict,
                "rc": reason_code,
                "ct": correct_target,
                "why": clean,
            },
        )  # fmt: skip
    ).scalar_one()
    await audit(
        conn, actor, "doctor_feedback", "intake_session", str(session_id), None,
        {"feedback_id": feedback_id, "verdict": verdict, "reason_code": reason_code,
         "correct_target": correct_target, "note": clean},
    )  # fmt: skip
    return int(feedback_id)


async def mark_false_alarm(
    conn: AsyncConnection, event_id: int, actor: Actor, reason: str
) -> dict[str, Any]:
    row = (
        (
            await conn.execute(
                text(
                    "SELECT id, session_id, rule_id, false_alarm FROM app.red_flag_events "
                    "WHERE id = :e FOR UPDATE"
                ),
                {"e": event_id},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        raise LearningError(404, "Red-flag alert not found.")
    if row["false_alarm"]:
        raise LearningError(409, "This alert is already marked as a false alarm.")
    await conn.execute(
        text(
            "UPDATE app.red_flag_events SET false_alarm = true, false_alarm_by = :a, "
            "false_alarm_at = now(), false_alarm_reason = :why WHERE id = :e"
        ),
        {"a": actor.id, "why": reason, "e": event_id},
    )
    await audit(
        conn, actor, "red_flag_false_alarm", "red_flag_event", str(event_id),
        {"false_alarm": False},
        {"false_alarm": True, "rule_id": row["rule_id"], "reason": reason,
         "session_id": str(row["session_id"])},
    )  # fmt: skip
    return {"event_id": event_id, "session_id": str(row["session_id"]), "rule_id": row["rule_id"]}


# ---- 2. queue, 3. review ----


def _queue_item(m: Any) -> dict[str, Any]:
    return {
        "session_id": str(m["session_id"]),
        "created_at": m["created_at"].isoformat(),
        "reasons": [{"code": r, "text": REASONS[r]} for r in m["reasons"]],
        "suggested_target": m["suggested_target"],
        "confidence": m["confidence"],
        "final_target": m["final_target"],
        "override_reason": m["override_reason"],
        "status": m["status"],
        "correct_target": m["correct_target"],
        "note": m["note"],
        "reviewed_by": m["reviewed_by"],
        "reviewed_at": m["reviewed_at"].isoformat() if m["reviewed_at"] else None,
        "patient_summary": m["patient_summary"],
        "doctor_card": m["doctor_card"],
        "priority": m["priority"],
        "doctor_reason": m["doctor_reason"],
        "doctor_label": m["doctor_label"],
        "doctor_note": m["doctor_note"],
    }


async def list_queue(
    conn: AsyncConnection,
    status: str | None = None,
    reason: str | None = None,
    session_id: UUID | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    rows = await conn.execute(
        text(
            "SELECT q.*, s.patient_summary, s.doctor_card FROM app.learning_queue q "
            "JOIN app.intake_sessions s ON s.id = q.session_id "
            "WHERE (CAST(:st AS text) IS NULL OR q.status = :st) "
            "AND (CAST(:r AS text) IS NULL OR :r = ANY(q.reasons)) "
            "AND (CAST(:sid AS uuid) IS NULL OR q.session_id = :sid) "
            "ORDER BY (q.priority = 'high') DESC, q.created_at DESC LIMIT :lim"
        ),
        {"st": status, "r": reason, "sid": session_id, "lim": limit},
    )
    return [_queue_item(m) for m in rows.mappings()]


async def review(
    conn: AsyncConnection, session_id: UUID, actor: Actor, correct_target: str, note: str | None
) -> dict[str, Any]:
    """pending -> reviewed. Only sessions in the queue; each is reviewed once."""
    items = await list_queue(conn, session_id=session_id, limit=1)
    if not items:
        raise LearningError(404, "This session is not in the learning queue.")
    item = items[0]
    inserted = (
        await conn.execute(
            text(
                "INSERT INTO app.learning_reviews (session_id, status, correct_target, note, "
                "reviewed_by, reviewer_role) VALUES (:s, 'reviewed', :t, :n, :a, :r) "
                "ON CONFLICT (session_id) DO NOTHING RETURNING session_id"
            ),
            {"s": session_id, "t": correct_target, "n": note, "a": actor.id, "r": actor.role},
        )
    ).first()
    if inserted is None:
        raise LearningError(409, "This session was already reviewed.")
    after = {
        "status": "reviewed",
        "correct_target": correct_target,
        "note": note,
        "reasons": [r["code"] for r in item["reasons"]],
        "suggested_target": item["suggested_target"],
    }
    await audit(
        conn, actor, "learning_review", "intake_session", str(session_id),
        {"status": "pending"}, after,
    )  # fmt: skip
    return {"session_id": str(session_id)} | after


# ---- 6. manager's Learning panel ----


async def learning_panel(conn: AsyncConnection, weeks: int = 8) -> dict[str, Any]:
    by_week = await conn.execute(
        text(
            "SELECT date_trunc('week', created_at AT TIME ZONE 'Asia/Kolkata')::date AS week, "
            "count(*) AS decided, "
            "count(*) FILTER (WHERE final_target <> suggested_target) AS overridden "
            "FROM app.intake_sessions "
            "WHERE final_target IS NOT NULL AND suggested_target IS NOT NULL AND NOT is_test "
            "AND created_at >= now() - make_interval(weeks => :w) "
            "GROUP BY 1 ORDER BY 1"
        ),
        {"w": weeks},
    )
    reasons = await conn.execute(
        text(
            "SELECT COALESCE(NULLIF(lower(btrim(override_reason)), ''), '(no reason given)') AS "
            "reason, count(*) AS n FROM app.intake_sessions "
            "WHERE final_target IS NOT NULL AND suggested_target IS NOT NULL "
            "AND final_target <> suggested_target AND NOT is_test "
            "AND created_at >= now() - make_interval(weeks => :w) "
            "GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 5"
        ),
        {"w": weeks},
    )
    queue = await conn.execute(
        text(
            "SELECT r AS reason, count(*) AS n FROM app.learning_queue, unnest(reasons) AS r "
            "WHERE status = 'pending' GROUP BY 1"
        )
    )
    pending = {m["reason"]: int(m["n"]) for m in queue.mappings()}
    doctor = await conn.execute(
        text(
            "SELECT f.reason_code, count(*) AS n FROM app.doctor_feedback f "
            "JOIN app.intake_sessions s ON s.id = f.session_id "
            "WHERE f.verdict = 'down' AND NOT s.is_test "
            "AND f.at >= now() - make_interval(weeks => :w) GROUP BY 1"
        ),
        {"w": weeks},
    )
    doctor_counts = {m["reason_code"]: int(m["n"]) for m in doctor.mappings()}
    # The queue view already leaves out test sessions (migration 0010).
    pending_row = (
        (
            await conn.execute(
                text(
                    "SELECT count(*) AS n, min(q.created_at) AS oldest, "
                    "coalesce(bool_or(s.simulated), false) AS simulated "
                    "FROM app.learning_queue q JOIN app.intake_sessions s ON s.id = q.session_id "
                    "WHERE q.status = 'pending'"
                )
            )
        )
        .mappings()
        .one()
    )
    total_pending = pending_row["n"]
    oldest = pending_row["oldest"]
    oldest_days = (
        None if oldest is None else (datetime.now(IST).date() - oldest.astimezone(IST).date()).days
    )
    return {
        "weeks": weeks,
        "override_rate_by_week": [
            {
                "week_start": m["week"].isoformat(),
                "decided": int(m["decided"]),
                "overridden": int(m["overridden"]),
                "override_rate": round(int(m["overridden"]) / int(m["decided"]), 4),
            }
            for m in by_week.mappings()
        ],
        "top_override_reasons": [
            {"reason": m["reason"], "count": int(m["n"])} for m in reasons.mappings()
        ],
        "queue_pending_total": int(total_pending),
        "queue_oldest_days": oldest_days,
        "queue_simulated": bool(pending_row["simulated"]),
        "queue_pending_by_reason": [
            {"code": code, "text": label, "count": pending.get(code, 0)}
            for code, label in REASONS.items()
        ],
        "doctor_thumbs_down_by_reason": [
            {"code": code, "text": label, "count": doctor_counts.get(code, 0)}
            for code, label in DOCTOR_REASONS.items()
        ],
    }
