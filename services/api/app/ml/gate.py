"""Accuracy and calibration measures, and the model release gate (T10).

A new no-show model is used only if it passes every check below on the held-out test months.
Otherwise the system keeps the current model, or, if there is none, the simple rules.

The thresholds were fixed before the first model was trained:
- AUC >= 0.65: ranks a no-show above an attended visit clearly more often than chance (0.5).
- Calibration error (ECE, 10 equal-size groups) <= 0.05: when it says 20%, about 15-25% miss.
- Brier skill >= 0.0: its Brier score is no worse than always guessing the average rate.
- At least 500 test appointments and 50 no-shows: enough to trust the numbers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any, Final

from sklearn.metrics import roc_auc_score

MIN_AUC: Final[float] = 0.65
MAX_ECE: Final[float] = 0.05
MIN_BRIER_SKILL: Final[float] = 0.0
MIN_TEST_ROWS: Final[int] = 500
MIN_TEST_NO_SHOWS: Final[int] = 50
BINS: Final[int] = 10


@dataclass(frozen=True)
class Bin:
    n: int
    mean_predicted: float
    observed_rate: float


def auc(labels: Sequence[int], probs: Sequence[float]) -> float | None:
    if len(set(labels)) < 2:
        return None
    return float(roc_auc_score(labels, probs))


def brier(labels: Sequence[int], probs: Sequence[float]) -> float:
    return sum((p - y) ** 2 for y, p in zip(labels, probs, strict=True)) / len(labels)


def reliability(labels: Sequence[int], probs: Sequence[float], bins: int = BINS) -> list[Bin]:
    """Equal-size groups by predicted risk: average prediction vs what actually happened."""
    order = sorted(range(len(probs)), key=lambda i: probs[i])
    out: list[Bin] = []
    for b in range(bins):
        idx = order[b * len(order) // bins : (b + 1) * len(order) // bins]
        if idx:
            out.append(
                Bin(
                    n=len(idx),
                    mean_predicted=sum(probs[i] for i in idx) / len(idx),
                    observed_rate=sum(labels[i] for i in idx) / len(idx),
                )
            )
    return out


def ece(bins: Sequence[Bin]) -> float:
    total = sum(b.n for b in bins)
    return sum(b.n * abs(b.mean_predicted - b.observed_rate) for b in bins) / total


@dataclass(frozen=True)
class Evaluation:
    rows: int
    no_shows: int
    base_rate_train: float
    auc: float | None
    brier: float
    brier_baseline: float  # always predicting the training average
    brier_skill: float
    ece: float
    bins: list[Bin]

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def evaluate(labels: Sequence[int], probs: Sequence[float], base_rate_train: float) -> Evaluation:
    bins = reliability(labels, probs)
    b = brier(labels, probs)
    baseline = brier(labels, [base_rate_train] * len(labels))
    return Evaluation(
        rows=len(labels),
        no_shows=sum(labels),
        base_rate_train=base_rate_train,
        auc=auc(labels, probs),
        brier=b,
        brier_baseline=baseline,
        brier_skill=1 - b / baseline if baseline else 0.0,
        ece=ece(bins),
        bins=bins,
    )


@dataclass(frozen=True)
class GateResult:
    passed: bool
    checks: dict[str, bool]
    thresholds: dict[str, float]

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def release_gate(ev: Evaluation) -> GateResult:
    checks = {
        "enough_test_rows": ev.rows >= MIN_TEST_ROWS,
        "enough_test_no_shows": ev.no_shows >= MIN_TEST_NO_SHOWS,
        "auc": ev.auc is not None and ev.auc >= MIN_AUC,
        "calibration_ece": ev.ece <= MAX_ECE,
        "brier_skill": ev.brier_skill >= MIN_BRIER_SKILL,
    }
    return GateResult(
        passed=all(checks.values()),
        checks=checks,
        thresholds={
            "min_auc": MIN_AUC,
            "max_ece": MAX_ECE,
            "min_brier_skill": MIN_BRIER_SKILL,
            "min_test_rows": MIN_TEST_ROWS,
            "min_test_no_shows": MIN_TEST_NO_SHOWS,
        },
    )
