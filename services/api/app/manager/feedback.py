"""Staff satisfaction: a 1-5 rating of the tool from any signed-in staff member (T12 Part B).

The optional comment is PII-redacted before it is stored (a staff member may type a patient's
name or phone). Each rating is audited like every other staff write.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.roles import Actor
from app.learning.queue import audit
from app.llm.redaction import KnownPII, redact


async def record_feedback(
    conn: AsyncConnection, actor: Actor, score: int, comment: str | None
) -> dict[str, Any]:
    clean = redact(comment.strip(), KnownPII()).text if comment and comment.strip() else None
    row = (
        await conn.execute(
            text(
                "INSERT INTO app.staff_feedback (role, score, comment, actor_id) "
                "VALUES (:r, :s, :c, :a) RETURNING id, at"
            ),
            {"r": actor.role, "s": score, "c": clean, "a": actor.id},
        )
    ).one()
    await audit(
        conn, actor, "staff_feedback", "staff_feedback", str(row[0]), None,
        {"score": score, "comment": clean},
    )  # fmt: skip
    return {"id": int(row[0]), "at": row[1].isoformat(), "score": score}
