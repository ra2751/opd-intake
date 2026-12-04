"""Mark missed appointments as no-show (T10).

An appointment that is still "booked" (the patient never checked in, and it was not cancelled)
becomes "no_show" once its slot start plus the grace period has passed. Arrival is recorded at
check-in (status "arrived", arrived_at set), so a patient who checked in, even late within the
grace period, is never marked. Each change writes app.audit_log.

    cd services/api && uv run python -m app.jobs.mark_no_shows          # run every 10 minutes

Grace period: NOSHOW_GRACE_MINUTES (default 30). Uses the local Docker database unless
MIGRATE_TARGET=supabase is set (CLAUDE.md §2, rule 10).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import ConfigError, read_env
from app.db.session import make_engine
from app.db.target import resolve_migration_target
from app.db.url import read_database_url

DEFAULT_GRACE_MINUTES: Final[int] = 30
ACTOR: Final[str] = "noshow_job"


@dataclass(frozen=True)
class Marked:
    appointment_id: str
    slot_start: datetime


def grace_minutes() -> int:
    raw = read_env("NOSHOW_GRACE_MINUTES")
    if raw is None:
        return DEFAULT_GRACE_MINUTES
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError("NOSHOW_GRACE_MINUTES must be a whole number of minutes") from exc
    if not 0 <= value <= 240:
        raise ConfigError("NOSHOW_GRACE_MINUTES must be between 0 and 240")
    return value


async def mark_no_shows(conn: AsyncConnection, now: datetime, grace: int) -> list[Marked]:
    """Flip every still-booked appointment whose slot started more than `grace` minutes before
    `now` to no_show, and audit each one. Arrived, cancelled and later ones are untouched."""
    cutoff = now - timedelta(minutes=grace)
    rows = (
        await conn.execute(
            text(
                "UPDATE his.appointments SET status = 'no_show' "
                "WHERE status = 'booked' AND slot_start < :cutoff "
                "RETURNING id, slot_start"
            ),
            {"cutoff": cutoff},
        )
    ).mappings()
    marked = [Marked(str(r["id"]), r["slot_start"]) for r in rows]
    for m in marked:
        await conn.execute(
            text(
                "INSERT INTO app.audit_log (actor_id, role, action, entity, entity_id, before, "
                "after) VALUES (:a, 'system', 'auto_no_show', 'appointment', :id, "
                "CAST(:b AS jsonb), CAST(:af AS jsonb))"
            ),
            {
                "a": ACTOR,
                "id": m.appointment_id,
                "b": json.dumps({"status": "booked"}),
                "af": json.dumps(
                    {
                        "status": "no_show",
                        "slot_start": m.slot_start.isoformat(),
                        "grace_minutes": grace,
                        "marked_at": now.isoformat(),
                    }
                ),
            },
        )
    return marked


async def run(database_url: str, now: datetime, grace: int) -> list[Marked]:
    engine = make_engine(database_url)
    try:
        async with engine.begin() as conn:
            return await mark_no_shows(conn, now, grace)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mark missed appointments as no-show.")
    parser.add_argument("--grace-minutes", type=int, default=None)
    args = parser.parse_args(argv)
    grace = args.grace_minutes if args.grace_minutes is not None else grace_minutes()
    target = resolve_migration_target(os.environ.get("MIGRATE_TARGET"), None)
    raw = read_database_url(target.url_variable)
    if raw is None:
        print(f"{target.url_variable} is not set", file=sys.stderr)
        return 2
    marked = asyncio.run(run(raw, datetime.now(UTC), grace))
    print(f"marked {len(marked)} appointments as no-show (grace {grace} min, {target.name})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
