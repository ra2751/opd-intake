"""Seed the simulated HIS with synthetic data.

    uv run python -m data.generators.seed --seed 42            # local test database (default)
    uv run python -m data.generators.seed --seed 42 --dry-run  # generate and check only

Target follows CLAUDE.md §2 rule 10: TEST_DATABASE_URL by default; Supabase only when
MIGRATE_TARGET=supabase is set explicitly.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import date

from app.db.target import resolve_migration_target
from app.db.url import read_database_url, to_async_url
from data.generators import config as cfg
from data.generators.generate import generate, summary, validate
from data.generators.load import load_dataset


def _signal_report(ds: object) -> dict[str, object]:
    """No-show rates by reminder and by distance band, to show the outcome carries signal."""
    from collections import defaultdict

    from data.generators.generate import Dataset

    assert isinstance(ds, Dataset)
    band_of = {p.id: p.distance_band for p in ds.patients}
    buckets: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # [no_show, decided]
    for a in ds.appointments:
        if a.slot_start.date() >= ds.as_of or a.status not in ("completed", "no_show"):
            continue
        keys = [f"reminder={a.reminder_sent}", f"band={band_of[a.patient_id]}"]
        for key in keys:
            buckets[key][1] += 1
            buckets[key][0] += a.status == "no_show"
    return {k: round(v[0] / v[1], 3) for k, v in sorted(buckets.items()) if v[1]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--seed", type=int, default=cfg.DEFAULT_SEED)
    parser.add_argument("--as-of", type=date.fromisoformat, default=cfg.DEFAULT_AS_OF)
    parser.add_argument("--dry-run", action="store_true", help="generate and check; do not load")
    args = parser.parse_args(argv)

    ds = generate(args.seed, args.as_of)
    report = summary(ds)
    report["no_show_rate_by"] = _signal_report(ds)
    failures = validate(ds)
    print(json.dumps(report, indent=2, sort_keys=True))
    if failures:
        print("SANITY CHECKS FAILED:", *failures, sep="\n  ", file=sys.stderr)
        return 1
    print("sanity checks: all passed")
    if args.dry_run:
        return 0

    target = resolve_migration_target(os.environ.get("MIGRATE_TARGET"), None)
    raw = read_database_url(target.url_variable)
    if raw is None:
        print(f"{target.url_variable} is not set", file=sys.stderr)
        return 1
    url = to_async_url(raw)
    counts = asyncio.run(
        load_dataset(
            url.host or "",
            url.port or 5432,
            url.username or "",
            url.password or "",
            url.database or "",
            ds,
        )
    )
    print(f"loaded into {target.name} ({url.host}:{url.port}/{url.database}): {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
