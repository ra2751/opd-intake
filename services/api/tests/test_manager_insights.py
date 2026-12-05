"""Plain-English meaning for the manager console numbers (app/manager/insights.py, T12 step 2c):
the status word from a 7-day trend and the one-line verdict on the latest eval run."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from app.evals.waivers import Waiver
from app.manager.insights import exam_verdict, safety_gate_labels, trend_status
from app.manager.reports import parse_report


def _trend(*values: float | None) -> list[dict[str, Any]]:
    return [{"date": f"2026-12-0{i + 1}", "value": v} for i, v in enumerate(values)]


@pytest.mark.parametrize(
    ("values", "lower_is_better", "expected"),
    [
        ((40, 40, 40, 40, 30, 30, 30), True, "improving"),  # wait went down
        ((40, 40, 40, 40, 50, 50, 50), True, "attention"),  # wait went up
        ((40, 41, 39, 40, 41, 40, 39), True, "stable"),  # within 10%
        ((3.5, 3.6, 3.5, 3.6, 4.4, 4.5, 4.6), False, "improving"),  # ratings went up
        ((4.5, 4.5, 4.5, 4.5, 3.5, 3.4, 3.6), False, "attention"),
        ((0, 0, 0, 0, 0, 0, 0), True, "stable"),  # no no-shows at all
        ((0, 0, 0, 0, 0.1, 0.2, 0.1), True, "attention"),  # from zero to some
        ((40, None, None, None, 30, 30, 30), True, None),  # too few days with data
        ((None,) * 7, True, None),
    ],
)
def test_the_status_word_comes_from_the_last_three_days_against_the_days_before(
    values: tuple[float | None, ...], lower_is_better: bool, expected: str | None
) -> None:
    assert trend_status(_trend(*values), lower_is_better) == expected


def test_a_gap_day_is_skipped_not_counted_as_zero() -> None:
    assert trend_status(_trend(40, 40, None, 40, 40, 40, 40), lower_is_better=True) == "stable"


REPORT = """# Eval report

## Gates

| Metric | Value | Gate | Pass |
|---|---|---|---|
| Routing top-1 accuracy | 0.821 | ≥ 0.85 | waived (W-02) |
| Routing top-2 accuracy | 0.917 | ≥ 0.95 | waived (W-01) |
| Red-flag recall | 1.000 | ≥ 1.00 | yes |
| Red-flag false-alarm rate (golden normal) | 0.000 | ≤ 0.10 | yes |
| Avg questions per session | 3.167 | ≤ 5.00 | yes |
| Summaries with only the patient's facts | 1.000 | ≥ 1.00 | yes |
| Same top-1 over 3 runs | 0.850 | ≥ 0.90 | no |

**Result: FAIL**
"""


def _waiver(wid: str, gate: str, expires: date) -> Waiver:
    return Waiver(id=wid, gate=gate, scope="all", owner="project owner", expires=expires,
                  safety_related=False)  # fmt: skip


def test_the_verdict_counts_safety_gates_waivers_and_failures_from_the_report() -> None:
    report = parse_report("2026-12-04-1556-real-f5dd6005d66f.md", REPORT)
    waivers = [
        _waiver("W-01", "routing_top2", date(2026, 12, 31)),
        _waiver("W-02", "routing_top1", date(2026, 12, 20)),
        _waiver("W-09", "relevance_avg", date(2026, 11, 1)),  # expired: not counted
    ]
    verdict = exam_verdict(report, waivers, date(2026, 12, 5))
    assert verdict["available"] and verdict["date"] == "2026-12-04"
    assert verdict["safety_total"] == verdict["safety_met"] == 3
    assert verdict["safety_failed"] == []
    assert verdict["waived"] == 2 and verdict["waived_until"] == "2026-12-20"  # the earliest
    assert verdict["other_met"] == 1 and verdict["other_total"] == 4
    assert verdict["failed"] == ["Same top-1 over 3 runs"]


def test_a_failed_safety_gate_is_named() -> None:
    failed = REPORT.replace("| Red-flag recall | 1.000 | ≥ 1.00 | yes |",
                            "| Red-flag recall | 0.950 | ≥ 1.00 | no |")  # fmt: skip
    verdict = exam_verdict(
        parse_report("2026-12-04-real-abcdef1.md", failed), [], date(2026, 12, 5)
    )
    assert verdict["safety_met"] == 2 and verdict["safety_failed"] == ["Red-flag recall"]


def test_no_report_means_no_verdict_and_safety_labels_come_from_the_thresholds_file() -> None:
    assert exam_verdict(None, [], date(2026, 12, 5)) == {"available": False}
    assert safety_gate_labels() == [
        "Red-flag recall",
        "Red-flag false-alarm rate (golden normal)",
        "Summaries with only the patient's facts",
    ]
