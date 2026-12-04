"""Database writes for the intake agent. Runs as the runtime role: SELECT, INSERT, UPDATE only."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


class IntakeStore:
    def __init__(self, engine: AsyncEngine, test_traffic: bool = False) -> None:
        self._engine = engine
        # Sessions from the eval suite, demo script and tests: left out of the learning queue,
        # KPIs and governance panels (T10b). Set in code only, never by the kiosk API.
        self._test_traffic = test_traffic

    async def create_session(self, patient_id: str, token_hash: str) -> UUID:
        async with self._engine.begin() as conn:
            value = (
                await conn.execute(
                    text(
                        "INSERT INTO app.intake_sessions (patient_ref, status, kiosk_token_hash, "
                        "is_test) VALUES (:p, 'started', :h, :t) RETURNING id"
                    ),
                    {"p": patient_id, "h": token_hash, "t": self._test_traffic},
                )
            ).scalar_one()
        return UUID(str(value))

    async def get_session(self, session_id: UUID) -> dict[str, Any] | None:
        async with self._engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT id, patient_ref, status, kiosk_token_hash "
                        "FROM app.intake_sessions WHERE id = :s"
                    ),
                    {"s": session_id},
                )
            ).first()
        return dict(row._mapping) if row else None

    async def decline_consent(self, session_id: UUID) -> None:
        """Unlink the session from the patient and count the decline anonymously."""
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE app.intake_sessions SET patient_ref = NULL, status = 'abandoned', "
                    "kiosk_token_hash = NULL WHERE id = :s"
                ),
                {"s": session_id},
            )
            await conn.execute(text("INSERT INTO app.consent_declines DEFAULT VALUES"))

    async def mark_consented(self, session_id: UUID) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE app.intake_sessions SET consent_at = now(), status = 'consented' "
                    "WHERE id = :s"
                ),
                {"s": session_id},
            )

    async def set_status(self, session_id: str, status: str) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text("UPDATE app.intake_sessions SET status = :st WHERE id = :s"),
                {"s": session_id, "st": status},
            )

    async def add_turn(
        self, session_id: str, n: int, question_id: str, question: str, answer: str
    ) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO app.intake_turns (session_id, n, question_id, question_text, "
                    "answer) VALUES (:s, :n, :q, :qt, :a) ON CONFLICT DO NOTHING"
                ),
                {"s": session_id, "n": n, "q": question_id, "qt": question, "a": answer},
            )

    async def record_metrics(
        self, session_id: str, questions_asked: int, rules_version: str
    ) -> None:
        """Questions asked and rules version; LLM calls, tokens and cost come from the gateway."""
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO app.ai_session_metrics (session_id, questions_asked, "
                    "rules_version) VALUES (:s, :q, :r) ON CONFLICT (session_id) DO UPDATE SET "
                    "questions_asked = EXCLUDED.questions_asked, "
                    "rules_version = EXCLUDED.rules_version"
                ),
                {"s": session_id, "q": questions_asked, "r": rules_version},
            )

    async def record_urgent(self, session_id: str, events: list[dict[str, str]]) -> None:
        """Urgent signs (rules with level urgent): red_flag_events rows for the staff feed and an
        audit entry. The session is not an emergency; the review flag is set with the summary."""
        async with self._engine.begin() as conn:
            for event in events:
                await conn.execute(
                    text(
                        "INSERT INTO app.red_flag_events (session_id, rule_id, matched_text) "
                        "VALUES (:s, :r, :m)"
                    ),
                    {"s": session_id, "r": event["rule_id"], "m": event["matched"]},
                )
            await conn.execute(
                text(
                    "INSERT INTO app.audit_log (actor_id, role, action, entity, entity_id, after) "
                    "VALUES ('kiosk', 'system', 'urgent_flag', 'intake_session', :s, "
                    "CAST(:after AS jsonb))"
                ),
                {
                    "s": session_id,
                    "after": json.dumps({"rule_ids": [e["rule_id"] for e in events]}),
                },
            )

    async def record_emergency(self, session_id: str, events: list[dict[str, str]]) -> None:
        """red_flag_events rows (the staff alert feed), status, and an audit entry."""
        async with self._engine.begin() as conn:
            for event in events:
                await conn.execute(
                    text(
                        "INSERT INTO app.red_flag_events (session_id, rule_id, matched_text) "
                        "VALUES (:s, :r, :m)"
                    ),
                    {"s": session_id, "r": event["rule_id"], "m": event["matched"]},
                )
            await conn.execute(
                text("UPDATE app.intake_sessions SET status = 'emergency' WHERE id = :s"),
                {"s": session_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO app.audit_log (actor_id, role, action, entity, entity_id, after) "
                    "VALUES ('kiosk', 'system', 'red_flag_alert', 'intake_session', :s, "
                    "CAST(:after AS jsonb))"
                ),
                {
                    "s": session_id,
                    "after": json.dumps({"rule_ids": [e["rule_id"] for e in events]}),
                },
            )

    async def save_summary(
        self,
        session_id: str,
        *,
        routed_target: str,
        confidence: float | None,
        top2: list[dict[str, float | str]] | None,
        needs_review: bool,
        review_reason: str | None,
        patient_summary: str,
        doctor_card: dict[str, Any],
        status: str,
    ) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE app.intake_sessions SET suggested_target = :t, confidence = :c, "
                    "top2 = CAST(:top2 AS jsonb), needs_review = :nr, review_reason = :rr, "
                    "patient_summary = :ps, doctor_card = CAST(:card AS jsonb), status = :st "
                    "WHERE id = :s"
                ),
                {
                    "s": session_id,
                    "t": routed_target,
                    "c": confidence,
                    "top2": json.dumps(top2) if top2 is not None else None,
                    "nr": needs_review,
                    "rr": review_reason,
                    "ps": patient_summary,
                    "card": json.dumps(doctor_card),
                    "st": status,
                },
            )

    async def next_token_no(self, prefix: str) -> str:
        async with self._engine.connect() as conn:
            count = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM app.intake_sessions WHERE token_no LIKE :p "
                        "AND (created_at AT TIME ZONE 'Asia/Kolkata')::date = "
                        "(now() AT TIME ZONE 'Asia/Kolkata')::date"
                    ),
                    {"p": f"{prefix}-%"},
                )
            ).scalar_one()
        return f"{prefix}-{int(count) + 1:03d}"

    async def save_booking(
        self, session_id: str, token_no: str, slot_id: str | None, review_reason: str | None
    ) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE app.intake_sessions SET status = 'booked', token_no = :t, "
                    "slot_id = CAST(:slot AS uuid), "
                    "needs_review = needs_review OR :flag, "
                    "review_reason = COALESCE(:rr, review_reason) WHERE id = :s"
                ),
                {
                    "s": session_id,
                    "t": token_no,
                    "slot": slot_id,
                    "flag": review_reason is not None,
                    "rr": review_reason,
                },
            )

    async def active_model(self) -> str | None:
        """The admin's model switch (app.settings.active_model): which model goes first."""
        async with self._engine.connect() as conn:
            value = (
                await conn.execute(text("SELECT active_model FROM app.settings WHERE id = 1"))
            ).scalar()
        return str(value) if value else None

    async def kill_switch_on(self) -> bool:
        async with self._engine.connect() as conn:
            value = (
                await conn.execute(text("SELECT kill_switch FROM app.settings WHERE id = 1"))
            ).scalar()
        return bool(value)
