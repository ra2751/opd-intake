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
from app.staff.kiosks import location_name

IST: Final[ZoneInfo] = ZoneInfo("Asia/Kolkata")
LIVE_STATUSES: Final[tuple[str, ...]] = ("awaiting_confirmation", "booked", "emergency")
DECIDABLE: Final[tuple[str, ...]] = ("awaiting_confirmation", "booked")
ROLE_WORDS: Final[dict[str, str]] = {
    "front_desk": "front desk",
    "doctor": "doctor",
    "manager": "manager",
    "admin": "admin",
}
UNSURE_LABEL: Final[str] = "Patient wasn't sure about a danger sign – please check"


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


def _patient(row: Any) -> dict[str, Any] | None:
    if row["patient_name"] is None:
        return None
    return {"name": row["patient_name"], "age": row["patient_age"], "sex": row["patient_sex"]}


_PLAIN_REVIEW: Final[tuple[tuple[str, str], ...]] = (
    ("low confidence", "AI was not sure (below 70%) – please confirm the clinic"),
    ("question cap reached", "AI ran out of questions – please confirm the clinic"),
    ("fixed questionnaire", "AI was not used (simple questions) – please confirm the clinic"),
    ("no slot booked", "No free time in this clinic – please give the patient a time"),
    ("clinic changed", "Clinic changed and no free time – please give the patient a time"),
)


def plain_review(reason: str | None, rules: RedFlagRules) -> list[str]:
    """The stored review reason (written for the learning queue and evals) in plain English for
    the front desk: "priority: unsure on danger sign: ..." becomes "Patient wasn't sure about a
    danger sign – please check". Several reasons are joined with "; " in the stored text."""
    if not reason:
        return []
    labels = {r.id: r.description for r in rules.rules}
    notes: list[str] = []
    for part in reason.split("; "):
        part = part.strip()
        if part.startswith("priority: "):
            part = part[len("priority: ") :]
        if part.startswith("unsure on danger sign"):
            note = UNSURE_LABEL
        elif (rule := part.split(" (", 1)[0]) in labels:
            note = f"Urgent sign: {labels[rule]} – please check"
        else:
            note = next((n for prefix, n in _PLAIN_REVIEW if part.startswith(prefix)), part)
        if note and note not in notes:
            notes.append(note)
    return notes


# A follow-up visit: the patient said yes to "Is this a follow-up for your ... visit?".
FOLLOW_UP: Final[str] = (
    "EXISTS (SELECT 1 FROM app.intake_turns t WHERE t.session_id = s.id "
    "AND t.question_id = 'follow_up' AND t.answer = 'yes')"
)
PATIENT_COLUMNS: Final[str] = "p.name AS patient_name, p.age AS patient_age, p.sex AS patient_sex"


def _alert_sort_key(alert: dict[str, Any]) -> tuple[int, str]:
    """Unacknowledged emergencies first (oldest first: the longest wait on top), then
    acknowledged emergencies, then urgent alerts the same way."""
    rank = (0 if alert["level"] == "emergency" else 2) + (1 if alert["acknowledged_at"] else 0)
    return rank, alert["alerted_at"]


async def live_queue(
    conn: AsyncConnection,
    rules: RedFlagRules,
    names: dict[str, str],
    day: date,
    locations: dict[str, str] | None = None,
) -> dict[str, Any]:
    start, end = day_bounds(day)
    rows = (
        await conn.execute(
            text(
                "SELECT s.id, s.created_at, s.status, s.token_no, s.suggested_target, "
                "s.confidence, s.final_target, s.decision, s.decided_by, s.override_reason, "
                "s.needs_review, s.review_reason, s.kiosk_id, sl.start_at, "
                "pr.name AS practitioner, a.id AS appointment_id, "
                "a.status AS appointment_status, s.doctor_card ->> 'chief_complaint' AS complaint, "
                f"{FOLLOW_UP} AS follow_up, {PATIENT_COLUMNS} "
                "FROM app.intake_sessions s "
                "LEFT JOIN his.patients p ON p.id::text = s.patient_ref "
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
    by_id = {r["id"]: r for r in sessions}
    events: dict[Any, list[dict[str, Any]]] = {}
    alerts: list[dict[str, Any]] = []
    if sessions:
        found = await conn.execute(
            text(
                "SELECT id, session_id, rule_id, alerted_at, false_alarm, acknowledged_at, "
                "acknowledged_by, resolved_at FROM app.red_flag_events "
                "WHERE session_id = ANY(:ids) ORDER BY alerted_at DESC, id DESC"
            ),
            {"ids": list(by_id)},
        )
        for e in found.mappings():
            flag = {
                "event_id": int(e["id"]),
                "rule_id": e["rule_id"],
                "false_alarm": bool(e["false_alarm"]),
                "resolved": e["resolved_at"] is not None,
            } | _flag(rules, e["rule_id"])
            events.setdefault(e["session_id"], []).append(flag)
            if e["false_alarm"] or e["resolved_at"] is not None:
                continue  # leaves the active list
            session = by_id[e["session_id"]]
            alerts.append(
                flag
                | {
                    "session_id": str(e["session_id"]),
                    "token_no": session["token_no"],
                    "patient": _patient(session),
                    "kiosk_location": location_name(session["kiosk_id"], locations or {}),
                    "alerted_at": e["alerted_at"].isoformat(),
                    "acknowledged_at": _iso(e["acknowledged_at"]),
                    "acknowledged_by": e["acknowledged_by"],
                }
            )
    alerts.sort(key=_alert_sort_key)
    items = []
    for r in sessions:
        review = r["review_reason"] or ""
        items.append(
            {
                "session_id": str(r["id"]),
                "created_at": r["created_at"].isoformat(),
                "status": r["status"],
                "token_no": r["token_no"],
                "patient": _patient(r),
                "complaint": r["complaint"],
                "follow_up": bool(r["follow_up"]),
                "suggested_target": r["suggested_target"],
                "suggested_name": names.get(r["suggested_target"] or ""),
                "confidence": r["confidence"],
                "low_confidence": review.startswith("low confidence"),
                "final_target": r["final_target"],
                "final_name": names.get(r["final_target"] or ""),
                "decision": r["decision"],
                "decided_by": r["decided_by"],
                "override_reason": r["override_reason"],
                "needs_review": bool(r["needs_review"]),
                "review_reason": r["review_reason"],
                "review_notes": plain_review(r["review_reason"], rules),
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


async def _event_for_update(conn: AsyncConnection, event_id: int) -> Any:
    row = (
        (
            await conn.execute(
                text(
                    "SELECT e.id, e.session_id, e.rule_id, e.false_alarm, e.acknowledged_at, "
                    "e.acknowledged_by, e.resolved_at, s.is_test FROM app.red_flag_events e "
                    "JOIN app.intake_sessions s ON s.id = e.session_id "
                    "WHERE e.id = :e FOR UPDATE OF e"
                ),
                {"e": event_id},
            )
        )
        .mappings()
        .first()
    )
    if row is None or row["is_test"]:
        raise LearningError(404, "Alert not found.")
    if row["false_alarm"]:
        raise LearningError(409, "This alert was marked as a false alarm.")
    if row["resolved_at"] is not None:
        raise LearningError(409, "This alert is already resolved.")
    return row


async def acknowledge_alert(conn: AsyncConnection, event_id: int, actor: Actor) -> dict[str, Any]:
    """Staff on the way: who and when, shown on the alert (audited). Once only."""
    row = await _event_for_update(conn, event_id)
    if row["acknowledged_at"] is not None:
        raise LearningError(409, f"Already acknowledged by {row['acknowledged_by']}.")
    by = who(actor)
    at = (
        await conn.execute(
            text(
                "UPDATE app.red_flag_events SET acknowledged_at = now(), acknowledged_by = :by "
                "WHERE id = :e RETURNING acknowledged_at"
            ),
            {"by": by, "e": event_id},
        )
    ).scalar_one()
    after = {"acknowledged_at": at.isoformat(), "acknowledged_by": by,
             "rule_id": row["rule_id"], "session_id": str(row["session_id"])}  # fmt: skip
    await audit(
        conn, actor, "alert_acknowledge", "red_flag_event", str(event_id),
        {"acknowledged_at": None}, after,
    )  # fmt: skip
    return {"event_id": event_id} | after


async def resolve_alert(conn: AsyncConnection, event_id: int, actor: Actor) -> dict[str, Any]:
    """The patient has been taken care of: the alert leaves the active list (audited). Only an
    acknowledged alert can be resolved, so every resolved alert shows who went."""
    row = await _event_for_update(conn, event_id)
    if row["acknowledged_at"] is None:
        raise LearningError(409, "Acknowledge the alert first (staff on the way).")
    by = who(actor)
    at = (
        await conn.execute(
            text(
                "UPDATE app.red_flag_events SET resolved_at = now(), resolved_by = :by "
                "WHERE id = :e RETURNING resolved_at"
            ),
            {"by": by, "e": event_id},
        )
    ).scalar_one()
    after = {"resolved_at": at.isoformat(), "resolved_by": by, "rule_id": row["rule_id"],
             "session_id": str(row["session_id"])}  # fmt: skip
    await audit(
        conn, actor, "alert_resolve", "red_flag_event", str(event_id),
        {"resolved_at": None, "acknowledged_by": row["acknowledged_by"]}, after,
    )  # fmt: skip
    return {"event_id": event_id} | after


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


def _doctor_where(day: date, clinic: str) -> tuple[str, str, dict[str, Any]]:
    """Today's patients for one clinic who are still to be seen (doctor queue)."""
    start, end = day_bounds(day)
    where = (
        "NOT s.is_test AND s.status = 'booked' AND s.doctor_card IS NOT NULL "
        "AND s.created_at >= :a AND s.created_at < :b AND s.seen_at IS NULL "
        "AND (a.status IS NULL OR a.status IN ('booked', 'arrived')) "
        "AND COALESCE(s.final_target, s.suggested_target) = :t"
    )
    joins = (
        "FROM app.intake_sessions s LEFT JOIN his.slots sl ON sl.id = s.slot_id "
        "LEFT JOIN his.practitioners pr ON pr.id = sl.practitioner_id "
        "LEFT JOIN his.patients p ON p.id::text = s.patient_ref "
        f"LEFT JOIN his.appointments a ON {SESSION_APPOINTMENT} AND a.status <> 'cancelled' "
    )
    return where, joins, {"a": start, "b": end, "t": clinic}


async def _last_visit(
    conn: AsyncConnection, names: dict[str, str], patient_ref: str | None, before: datetime
) -> dict[str, Any] | None:
    if not patient_ref:
        return None
    row = (
        (
            await conn.execute(
                text(
                    "SELECT a.slot_start, d.code FROM his.appointments a "
                    "JOIN his.slots sl ON sl.id = a.slot_id "
                    "JOIN his.practitioners pr ON pr.id = sl.practitioner_id "
                    "JOIN his.departments d ON d.id = pr.department_id "
                    "WHERE a.patient_id::text = :p AND a.status = 'completed' "
                    "AND a.slot_start < :before ORDER BY a.slot_start DESC LIMIT 1"
                ),
                {"p": patient_ref, "before": before},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return {
        "date": row["slot_start"].astimezone(IST).date().isoformat(),
        "clinic": row["code"],
        "clinic_name": names.get(row["code"], row["code"]),
    }


async def doctor_next(
    conn: AsyncConnection, names: dict[str, str], day: date, clinic: str
) -> dict[str, Any]:
    """The doctor's own clinic only. The patient called in (not yet seen) comes first; otherwise
    the next by appointment time. `waiting` counts this clinic's patients not yet called in."""
    where, joins, params = _doctor_where(day, clinic)
    waiting = (
        await conn.execute(
            text(f"SELECT count(*) {joins} WHERE {where} AND s.called_in_at IS NULL"), params
        )
    ).scalar_one()
    row = (
        (
            await conn.execute(
                text(
                    "SELECT s.id, s.token_no, s.doctor_card, s.suggested_target, s.final_target, "
                    "s.decision, s.decided_by, s.override_reason, s.confidence, s.review_reason, "
                    "s.patient_ref, s.created_at, s.called_in_at, s.called_in_by, sl.start_at, "
                    f"pr.name AS practitioner, {FOLLOW_UP} AS follow_up, {PATIENT_COLUMNS}, "
                    "EXISTS (SELECT 1 FROM app.doctor_feedback f WHERE f.session_id = s.id) "
                    f"AS feedback_given {joins} WHERE {where} "
                    "ORDER BY s.called_in_at IS NULL, s.called_in_at, sl.start_at NULLS LAST, "
                    "s.created_at LIMIT 1"
                ),
                params,
            )
        )
        .mappings()
        .first()
    )
    base = {"clinic": clinic, "clinic_name": names.get(clinic, clinic), "waiting": int(waiting)}
    if row is None:
        return base | {"patient": None}
    card = (
        row["doctor_card"]
        if isinstance(row["doctor_card"], dict)
        else json.loads(row["doctor_card"])
    )
    target = row["final_target"] or row["suggested_target"]
    answers = [a for a in card.get("answers") or [] if a.get("question") != DANGER_SCREEN_QUESTION]
    follow_up = bool(row["follow_up"])
    return base | {
        "patient": {
            "session_id": str(row["id"]),
            "token_no": row["token_no"],
            "patient": _patient(row),
            "status": "called_in" if row["called_in_at"] else "waiting",
            "called_in_at": _iso(row["called_in_at"]),
            "slot_start": _iso(row["start_at"]),
            "practitioner_name": row["practitioner"],
            "clinic": target,
            "clinic_name": names.get(target, target),
            "confidence": row["confidence"],
            "low_confidence": (row["review_reason"] or "").startswith("low confidence"),
            "follow_up": follow_up,
            "last_visit": await _last_visit(conn, names, row["patient_ref"], row["created_at"])
            if follow_up
            else None,
            "chief_complaint": card.get("chief_complaint"),
            "duration": card.get("duration"),
            "answers": answers,
            "danger_signs_ticked": _ticked(card),
            "red_flag_result": card.get("red_flag_result"),
            "confirmed_by": _confirmed(row),
            "feedback_given": bool(row["feedback_given"]),
        },
    }


async def _consult_row(conn: AsyncConnection, session_id: UUID, actor: Actor) -> Any:
    row = (
        (
            await conn.execute(
                text(
                    "SELECT s.id, s.token_no, s.is_test, s.status, s.called_in_at, s.seen_at, "
                    "s.created_at, COALESCE(s.final_target, s.suggested_target) AS clinic, "
                    "a.id AS appointment_id, a.status AS appointment_status "
                    "FROM app.intake_sessions s "
                    f"LEFT JOIN his.appointments a ON {SESSION_APPOINTMENT} "
                    "AND a.status <> 'cancelled' WHERE s.id = :s FOR UPDATE OF s"
                ),
                {"s": session_id},
            )
        )
        .mappings()
        .first()
    )
    if row is None or row["is_test"] or row["status"] != "booked":
        raise LearningError(404, "Patient not found in your queue.")
    if row["clinic"] != actor.clinic:
        raise LearningError(403, "This patient is booked in another clinic.")
    return row


async def call_in(conn: AsyncConnection, session_id: UUID, actor: Actor) -> dict[str, Any]:
    """The doctor calls the patient in (audited). One patient at a time per clinic."""
    row = await _consult_row(conn, session_id, actor)
    if row["called_in_at"] is not None:
        raise LearningError(409, "This patient is already called in.")
    start, end = day_bounds(row["created_at"].astimezone(IST).date())
    busy = (
        await conn.execute(
            text(
                "SELECT token_no FROM app.intake_sessions WHERE NOT is_test "
                "AND COALESCE(final_target, suggested_target) = :t AND called_in_at IS NOT NULL "
                "AND seen_at IS NULL AND created_at >= :a AND created_at < :b LIMIT 1"
            ),
            {"t": actor.clinic, "a": start, "b": end},
        )
    ).first()
    if busy is not None:
        raise LearningError(409, f"Finish with token {busy[0]} first (mark them as seen).")
    by = who(actor)
    at = (
        await conn.execute(
            text(
                "UPDATE app.intake_sessions SET called_in_at = now(), called_in_by = :by "
                "WHERE id = :s RETURNING called_in_at"
            ),
            {"by": by, "s": session_id},
        )
    ).scalar_one()
    after = {"called_in_at": at.isoformat(), "called_in_by": by, "clinic": actor.clinic}
    await audit(
        conn, actor, "doctor_call_in", "intake_session", str(session_id),
        {"called_in_at": None}, after,
    )  # fmt: skip
    return {"session_id": str(session_id), "token_no": row["token_no"],
            "appointment_id": str(row["appointment_id"]) if row["appointment_id"] else None,
            "appointment_status": row["appointment_status"]} | after  # fmt: skip


async def mark_seen(conn: AsyncConnection, session_id: UUID, actor: Actor) -> dict[str, Any]:
    """The consultation is over (audited); the next patient comes up."""
    row = await _consult_row(conn, session_id, actor)
    if row["called_in_at"] is None:
        raise LearningError(409, "Call the patient in first.")
    if row["seen_at"] is not None:
        raise LearningError(409, "This patient is already marked as seen.")
    by = who(actor)
    at = (
        await conn.execute(
            text(
                "UPDATE app.intake_sessions SET seen_at = now(), seen_by = :by "
                "WHERE id = :s RETURNING seen_at"
            ),
            {"by": by, "s": session_id},
        )
    ).scalar_one()
    minutes = round((at - row["called_in_at"]).total_seconds() / 60, 1)
    after = {"seen_at": at.isoformat(), "seen_by": by, "consult_minutes": minutes}
    await audit(
        conn, actor, "doctor_seen", "intake_session", str(session_id),
        {"seen_at": None, "called_in_at": row["called_in_at"].isoformat()}, after,
    )  # fmt: skip
    return {"session_id": str(session_id), "token_no": row["token_no"],
            "appointment_id": str(row["appointment_id"]) if row["appointment_id"] else None,
            "appointment_status": row["appointment_status"]} | after  # fmt: skip
