"""Mark existing sessions as test traffic (T10b), so they leave the learning queue and panels.

New eval, demo and test sessions are marked when they are created (`create_app(test_traffic=
True)`). This command is for sessions made before the flag existed:

    cd services/api && uv run python -m app.learning.mark_test \\
        --created-before 2026-12-04T13:00+05:30 --confirm

Without --confirm it only counts. One audit entry records the count and the cut-off. Uses the
local Docker database unless MIGRATE_TARGET=supabase is set.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.session import make_engine
from app.db.target import resolve_migration_target
from app.db.url import read_database_url


async def mark_test_sessions(
    conn: AsyncConnection, created_before: datetime, actor_id: str, apply: bool
) -> int:
    if created_before.tzinfo is None:
        raise ValueError("--created-before needs a time zone, e.g. 2026-12-04T13:00+05:30")
    where = "WHERE NOT is_test AND created_at < :before"
    if not apply:
        count = (
            await conn.execute(
                text(f"SELECT count(*) FROM app.intake_sessions {where}"),
                {"before": created_before},
            )
        ).scalar_one()
        return int(count)
    marked = (
        await conn.execute(
            text(f"UPDATE app.intake_sessions SET is_test = true {where} RETURNING id"),
            {"before": created_before},
        )
    ).all()
    await conn.execute(
        text(
            "INSERT INTO app.audit_log (actor_id, role, action, entity, entity_id, before, after) "
            "VALUES (:a, 'admin', 'mark_test_sessions', 'intake_session', NULL, "
            "CAST(:b AS jsonb), CAST(:af AS jsonb))"
        ),
        {
            "a": actor_id,
            "b": json.dumps({"is_test": False}),
            "af": json.dumps(
                {"is_test": True, "sessions": len(marked),
                 "created_before": created_before.isoformat()}
            ),
        },
    )  # fmt: skip
    return len(marked)


async def _run(raw: str, before: datetime, apply: bool) -> int:
    engine = make_engine(raw)
    try:
        async with engine.begin() as conn:
            return await mark_test_sessions(conn, before, "mark_test_command", apply)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mark existing sessions as test traffic.")
    parser.add_argument("--created-before", type=datetime.fromisoformat, required=True)
    parser.add_argument("--confirm", action="store_true", help="apply (otherwise only count)")
    args = parser.parse_args(argv)
    target = resolve_migration_target(os.environ.get("MIGRATE_TARGET"), None)
    raw = read_database_url(target.url_variable)
    if raw is None:
        print(f"{target.url_variable} is not set", file=sys.stderr)
        return 2
    try:
        count = asyncio.run(_run(raw, args.created_before, args.confirm))
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    verb = "marked" if args.confirm else "would mark (add --confirm)"
    print(f"{verb} {count} sessions as test traffic on {target.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
