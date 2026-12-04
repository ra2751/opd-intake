"""Score booked appointments with the active no-show scorer and store the result (T10).

    cd services/api && uv run python -m app.ml.score --date 2026-12-05   # default: tomorrow

The active model is used only if it passed the release gate; otherwise the simple rules.
Uses the local Docker database unless MIGRATE_TARGET=supabase is set.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import date, datetime, timedelta

from app.db.session import make_engine
from app.db.target import resolve_migration_target
from app.db.url import read_database_url
from app.ml import store
from app.ml.features import IST


def tomorrow() -> date:
    return datetime.now(IST).date() + timedelta(days=1)


async def run(database_url: str, day: date, actor_id: str = "noshow_score") -> tuple[int, str]:
    engine = make_engine(database_url)
    try:
        async with engine.begin() as conn:
            scorer = await store.active_scorer(conn)
            count = await store.score_day(conn, day, scorer, actor_id)
    finally:
        await engine.dispose()
    return count, scorer.version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score booked appointments for no-show risk.")
    parser.add_argument("--date", type=date.fromisoformat, default=tomorrow())
    args = parser.parse_args(argv)
    target = resolve_migration_target(os.environ.get("MIGRATE_TARGET"), None)
    raw = read_database_url(target.url_variable)
    if raw is None:
        print(f"{target.url_variable} is not set", file=sys.stderr)
        return 2
    count, version = asyncio.run(run(raw, args.date))
    print(f"scored {count} booked appointments on {args.date} with {version} ({target.name})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
