"""Read gateway traces back from Langfuse (free: no LLM call).

cd services/api && uv run python -m app.llm.trace_lookup <trace_id> ... [--hours 24]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta

from app.config import LangfuseSettings
from app.llm.tracing import fetch_generation, summarize_generation


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace_ids", nargs="+")
    parser.add_argument("--hours", type=float, default=24.0, help="search window, default 24")
    args = parser.parse_args()
    settings = LangfuseSettings.from_env()
    until = datetime.now(UTC)
    since = until - timedelta(hours=args.hours)
    missing = 0
    for trace_id in args.trace_ids:
        row = fetch_generation(settings, trace_id, since, until)
        if row is None:
            print(f"{trace_id}: not found in the last {args.hours:g} h (ingestion can lag)")
            missing += 1
            continue
        print(json.dumps(summarize_generation(row), indent=2, ensure_ascii=False))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
