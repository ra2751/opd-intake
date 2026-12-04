"""Judge-vs-human agreement on the hand-scored sample (T9).

    cd services/api
    uv run python -m app.evals.agreement ../../evals/reports/<stem>-human-scoring.csv

Fill the `human_score` column (1-5) first. Prints exact agreement, agreement within one point,
and agreement on pass/fail (score >= 4, the relevance gate's bar).
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path


def agreement(rows: list[dict[str, str]]) -> dict[str, float]:
    pairs = [
        (int(r["judge_score"]), int(r["human_score"])) for r in rows if r["human_score"].strip()
    ]
    if not pairs:
        raise ValueError("no human scores filled in")
    n = len(pairs)
    return {
        "scored": float(n),
        "exact": sum(j == h for j, h in pairs) / n,
        "within_one": sum(abs(j - h) <= 1 for j, h in pairs) / n,
        "pass_fail": sum((j >= 4) == (h >= 4) for j, h in pairs) / n,
        "judge_mean": sum(j for j, _ in pairs) / n,
        "human_mean": sum(h for _, h in pairs) / n,
    }


def latest_scored_sheet(
    folder: Path, exclude: Path | None = None
) -> tuple[str, dict[str, float]] | None:
    """The newest hand-scoring sheet in `folder` with human scores filled in, and its agreement."""
    sheets = sorted(folder.glob("*-human-scoring.csv"), key=lambda p: p.stat().st_mtime)
    for sheet in reversed(sheets):
        if exclude is not None and sheet.resolve() == exclude.resolve():
            continue
        with sheet.open(encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        if any(r.get("human_score", "").strip() for r in rows):
            return sheet.name, agreement(rows)
    return None


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    with Path(sys.argv[1]).open(encoding="utf-8") as fh:
        result = agreement(list(csv.DictReader(fh)))
    print(f"scored {int(result['scored'])} questions")
    print(
        f"exact agreement {result['exact']:.0%}; within one point {result['within_one']:.0%}; "
        f"pass/fail (>= 4) {result['pass_fail']:.0%}"
    )
    print(f"mean score: judge {result['judge_mean']:.2f}, human {result['human_mean']:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
