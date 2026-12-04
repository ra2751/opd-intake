"""Train, test and (if it passes the release gate) switch to a new no-show model (T10).

    cd services/api && uv run python -m app.ml.train --as-of 2026-12-04

Steps:
1. History: every appointment that ended as completed or no-show before --as-of (cancelled
   visits are left out).
2. Time-based split: the last --test-days days are the test set; everything earlier trains the
   model. The model never sees the test months.
3. Logistic regression (scikit-learn), then AUC, Brier score, calibration and fairness by age
   band and distance on the test set.
4. Release gate (app/ml/gate.py). The model is saved either way; it becomes the active model
   only if it passes. Otherwise the current model stays, or the simple rules if there is none.

Uses the local Docker database unless MIGRATE_TARGET=supabase is set (CLAUDE.md §2, rule 10).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from sklearn.linear_model import LogisticRegression
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import REPO_ROOT
from app.db.session import make_engine
from app.db.target import resolve_migration_target
from app.db.url import read_database_url
from app.ml import store
from app.ml.features import FEATURES, IST, AppointmentRow, Example, build_examples, matrix
from app.ml.gate import Evaluation, GateResult, auc, evaluate, release_gate
from app.ml.model import RULES_HIGH_RISK, NoShowModel, RulesScorer

DEFAULT_TEST_DAYS = 42
AGE_BANDS: tuple[tuple[str, int, int], ...] = (
    ("1-17", 1, 17),
    ("18-39", 18, 39),
    ("40-59", 40, 59),
    ("60+", 60, 130),
)
REPORT_DIR = REPO_ROOT / "evals" / "reports"
FIGURE_PATH = REPO_ROOT / "docs" / "figures" / "noshow_reliability.svg"


@dataclass(frozen=True)
class TrainResult:
    model: NoShowModel
    data_cutoff: date
    test_start: date
    train_rows: int
    test_rows: int
    evaluation: Evaluation
    gate: GateResult
    fairness: dict[str, list[dict[str, Any]]]
    rules_auc: float | None  # the simple-rules fallback on the same test months, for comparison
    rules_fairness: dict[str, list[dict[str, Any]]]


def _day(e: Example) -> date:
    return e.row.slot_start.astimezone(IST).date()


def _version(as_of: date, params: dict[str, Any]) -> str:
    digest = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:8]
    return f"noshow-lr-{as_of:%Y%m%d}-{digest}"


def age_band(age: int | None) -> str:
    for name, lo, hi in AGE_BANDS:
        if age is not None and lo <= age <= hi:
            return name
    return "unknown"


def fairness(
    examples: Sequence[Example], probs: Sequence[float], threshold: float
) -> dict[str, list[dict[str, Any]]]:
    """Per age band and distance band: size, actual and predicted no-show rate, AUC, flagged."""
    groupings: dict[str, Callable[[Example], str]] = {
        "age_band": lambda e: age_band(e.row.age),
        "distance_band": lambda e: e.row.distance_band or "unknown",
    }
    out: dict[str, list[dict[str, Any]]] = {}
    for name, key in groupings.items():
        groups: dict[str, list[int]] = {}
        for i, e in enumerate(examples):
            groups.setdefault(key(e), []).append(i)
        rows = []
        for group in sorted(groups):
            idx = groups[group]
            labels = [examples[i].label for i in idx]
            p = [probs[i] for i in idx]
            group_auc = auc(labels, p)
            rows.append(
                {
                    "group": group,
                    "n": len(idx),
                    "actual_rate": sum(labels) / len(idx),
                    "predicted_rate": sum(p) / len(idx),
                    "auc": group_auc,
                    "flagged_share": sum(1 for v in p if v >= threshold) / len(idx),
                }
            )
        out[name] = rows
    return out


def train(
    history: Sequence[AppointmentRow], as_of: date, test_days: int = DEFAULT_TEST_DAYS
) -> TrainResult:
    test_start = as_of - timedelta(days=test_days)
    examples = [e for e in build_examples(history) if _day(e) < as_of]
    train_set = [e for e in examples if _day(e) < test_start]
    test_set = [e for e in examples if _day(e) >= test_start]
    if not train_set or not test_set:
        raise ValueError("not enough history for a time-based split")
    y_train = [e.label for e in train_set]
    fit = LogisticRegression(C=1.0, max_iter=1000)
    fit.fit(matrix(train_set), y_train)
    means = {name: sum(e.features[name] for e in train_set) / len(train_set) for name in FEATURES}
    draft = NoShowModel(
        version="draft",
        intercept=round(float(fit.intercept_[0]), 6),
        weights={n: round(float(w), 6) for n, w in zip(FEATURES, fit.coef_[0], strict=True)},
        means={n: round(v, 6) for n, v in means.items()},
    )
    model = NoShowModel(
        version=_version(as_of, draft.to_params()),
        intercept=draft.intercept,
        weights=draft.weights,
        means=draft.means,
    )
    probs = [model.probability(e.features) for e in test_set]
    labels = [e.label for e in test_set]
    ev = evaluate(labels, probs, base_rate_train=sum(y_train) / len(y_train))
    rules_risk = [RulesScorer().score(e.features, e.prior_no_shows_raw).risk for e in test_set]
    return TrainResult(
        model=model,
        data_cutoff=as_of,
        test_start=test_start,
        train_rows=len(train_set),
        test_rows=len(test_set),
        evaluation=ev,
        gate=release_gate(ev),
        fairness=fairness(test_set, probs, model.high_risk_threshold),
        rules_auc=auc(labels, rules_risk),
        rules_fairness=fairness(test_set, rules_risk, RULES_HIGH_RISK),
    )


# ---- report and plot ----


def reliability_svg(ev: Evaluation) -> str:
    """Predicted vs actual no-show rate per risk group. On the diagonal = well calibrated."""
    size, pad = 360, 50
    top = max(0.5, max(max(b.mean_predicted, b.observed_rate) for b in ev.bins) * 1.1)

    def x(v: float) -> float:
        return pad + v / top * size

    def y(v: float) -> float:
        return pad + size - v / top * size

    points = " ".join(f"{x(b.mean_predicted):.1f},{y(b.observed_rate):.1f}" for b in ev.bins)
    dots = "".join(
        f'<circle cx="{x(b.mean_predicted):.1f}" cy="{y(b.observed_rate):.1f}" r="4" '
        'fill="#1f5f99"/>'
        for b in ev.bins
    )
    ticks = "".join(
        f'<text x="{x(t):.1f}" y="{pad + size + 18}" font-size="11" text-anchor="middle">'
        f"{t:.0%}</text>"
        f'<text x="{pad - 8}" y="{y(t) + 4:.1f}" font-size="11" text-anchor="end">{t:.0%}</text>'
        for t in [i * top / 5 for i in range(6)]
    )
    w = size + 2 * pad
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{w + 20}" '
        f'viewBox="0 0 {w} {w + 20}" font-family="sans-serif">'
        f'<rect width="{w}" height="{w + 20}" fill="#ffffff"/>'
        f'<text x="{w / 2}" y="22" font-size="14" text-anchor="middle">'
        "No-show model: predicted vs actual (test months)</text>"
        f'<rect x="{pad}" y="{pad}" width="{size}" height="{size}" fill="none" stroke="#999"/>'
        f'<line x1="{x(0)}" y1="{y(0)}" x2="{x(top)}" y2="{y(top)}" stroke="#999" '
        'stroke-dasharray="4 4"/>'
        f'<polyline points="{points}" fill="none" stroke="#1f5f99" stroke-width="2"/>'
        f"{dots}{ticks}"
        f'<text x="{w / 2}" y="{pad + size + 38}" font-size="12" text-anchor="middle">'
        "Predicted no-show rate (10 equal-size groups)</text>"
        f'<text x="14" y="{pad + size / 2}" font-size="12" text-anchor="middle" '
        f'transform="rotate(-90 14 {pad + size / 2})">Actual no-show rate</text>'
        "</svg>\n"
    )


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.1%}"


def _num(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.3f}"


def report_markdown(r: TrainResult, activated: bool, active_before: str | None) -> str:
    ev, g = r.evaluation, r.gate
    lines = [
        f"# No-show model training report: {r.model.version}",
        "",
        f"- Trained: {datetime.now(IST):%Y-%m-%d %H:%M} IST. History before {r.data_cutoff}.",
        f"- Time-based split: train = visits before {r.test_start} ({r.train_rows} rows); "
        f"test = {r.test_start} to {r.data_cutoff - timedelta(days=1)} ({r.test_rows} rows, "
        f"{ev.no_shows} no-shows).",
        f"- Release gate: **{'PASS' if g.passed else 'FAIL'}**. "
        + (
            "Activated."
            if activated
            else f"Not activated; still using {active_before or 'the simple rules (rules-v1)'}."
        ),
        "",
        "## Accuracy on the test months",
        "",
        "| Measure | Value | Gate |",
        "|---|---|---|",
        f"| AUC | {_num(ev.auc)} | >= {g.thresholds['min_auc']} |",
        f"| AUC of the simple rules (rules-v1), same months | {_num(r.rules_auc)} | |",
        f"| Brier score | {ev.brier:.4f} | (lower is better) |",
        f"| Brier, always guessing the average ({ev.base_rate_train:.1%}) | "
        f"{ev.brier_baseline:.4f} | |",
        f"| Brier skill (1 - model / average guess) | {ev.brier_skill:.3f} | "
        f">= {g.thresholds['min_brier_skill']} |",
        f"| Calibration error (ECE, 10 groups) | {ev.ece:.4f} | <= {g.thresholds['max_ece']} |",
        f"| Test rows / no-shows | {ev.rows} / {ev.no_shows} | >= "
        f"{int(g.thresholds['min_test_rows'])} / {int(g.thresholds['min_test_no_shows'])} |",
        "",
        "Checks: " + ", ".join(f"{k} {'pass' if v else 'FAIL'}" for k, v in g.checks.items()),
        "",
        "## Reliability (predicted vs actual, 10 equal-size groups)",
        "",
        "| Group | Appointments | Predicted | Actual |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {i + 1} | {b.n} | {_pct(b.mean_predicted)} | {_pct(b.observed_rate)} |"
        for i, b in enumerate(ev.bins)
    ]
    lines += [
        "",
        "## Weights (what raises or lowers the risk)",
        "",
        "| Feature | Weight | Training average |",
        "|---|---|---|",
    ]
    lines += [f"| {n} | {r.model.weights[n]:+.3f} | {r.model.means[n]:.3f} |" for n in FEATURES]
    lines += [f"| intercept | {r.model.intercept:+.3f} | |", ""]
    tables = [
        ("model", r.fairness, r.model.high_risk_threshold, "Predicted"),
        ("simple rules (rules-v1)", r.rules_fairness, RULES_HIGH_RISK, "Rules score"),
    ]
    for who, fair, threshold, predicted in tables:
        for name, rows in fair.items():
            lines += [
                f"## Fairness by {name.replace('_', ' ')}: {who} (test months)",
                "",
                f"| Group | n | Actual | {predicted} (average) | AUC | Flagged high risk "
                f"(>= {threshold:.0%}) |",
                "|---|---|---|---|---|---|",
            ]
            lines += [
                f"| {row['group']} | {row['n']} | {_pct(row['actual_rate'])} | "
                f"{_pct(row['predicted_rate'])} | {_num(row['auc'])} | "
                f"{_pct(row['flagged_share'])} |"
                for row in rows
            ]
            lines.append("")
    return "\n".join(lines)


# ---- command ----


async def train_and_register(
    conn: AsyncConnection,
    history: Sequence[AppointmentRow],
    as_of: date,
    test_days: int = DEFAULT_TEST_DAYS,
    activate: bool = True,
    actor_id: str = "noshow_train",
) -> tuple[TrainResult, bool, str | None]:
    """Train, save with metrics and gate result, and switch in only if the gate passed.
    Returns (result, activated, version active before)."""
    result = train(history, as_of, test_days)
    await store.insert_model(
        conn,
        version=result.model.version,
        data_cutoff=as_of,
        train_rows=result.train_rows,
        test_rows=result.test_rows,
        params=result.model.to_params(),
        metrics={
            "evaluation": result.evaluation.to_json(),
            "fairness": result.fairness,
            "test_start": result.test_start.isoformat(),
            "rules_auc": result.rules_auc,
            "rules_fairness": result.rules_fairness,
        },
        gate=result.gate.to_json(),
        passed=result.gate.passed,
    )
    await store.audit(
        conn,
        actor_id,
        "noshow_model_trained",
        result.model.version,
        None,
        {
            "version": result.model.version,
            "passed_gate": result.gate.passed,
            "auc": result.evaluation.auc,
            "ece": result.evaluation.ece,
        },
    )
    active_before = await store.active_version(conn)
    activated = False
    if activate and result.gate.passed:
        activated = await store.activate(conn, result.model.version, actor_id)
    elif not result.gate.passed:
        await store.audit(
            conn,
            actor_id,
            "noshow_model_rejected",
            result.model.version,
            None,
            {"version": result.model.version, "kept": active_before or "rules-v1"},
        )
    return result, activated, active_before


async def run(
    database_url: str,
    as_of: date,
    test_days: int,
    activate: bool,
    report_dir: Path | None,
    figure_path: Path | None,
    actor_id: str = "noshow_train",
) -> tuple[TrainResult, bool]:
    engine = make_engine(database_url)
    try:
        async with engine.begin() as conn:
            history = await store.load_history(conn, as_of)
            result, activated, active_before = await train_and_register(
                conn, history, as_of, test_days, activate, actor_id
            )
    finally:
        await engine.dispose()
    if report_dir is not None:
        report_dir.mkdir(parents=True, exist_ok=True)
        path = report_dir / f"{result.model.version}.md"
        path.write_text(report_markdown(result, activated, active_before), encoding="utf-8")
        print(f"report: {path}")
    if figure_path is not None:
        figure_path.parent.mkdir(parents=True, exist_ok=True)
        figure_path.write_text(reliability_svg(result.evaluation), encoding="utf-8")
        print(f"reliability plot: {figure_path}")
    return result, activated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--as-of", type=date.fromisoformat, default=datetime.now(IST).date())
    parser.add_argument("--test-days", type=int, default=DEFAULT_TEST_DAYS)
    parser.add_argument(
        "--no-activate", action="store_true", help="save and report only; never switch"
    )
    parser.add_argument("--no-files", action="store_true", help="do not write report or plot")
    args = parser.parse_args(argv)
    target = resolve_migration_target(os.environ.get("MIGRATE_TARGET"), None)
    raw = read_database_url(target.url_variable)
    if raw is None:
        print(f"{target.url_variable} is not set", file=sys.stderr)
        return 2
    result, activated = asyncio.run(
        run(
            raw,
            args.as_of,
            args.test_days,
            not args.no_activate,
            None if args.no_files else REPORT_DIR,
            None if args.no_files else FIGURE_PATH,
        )
    )
    ev = result.evaluation
    print(
        f"{result.model.version} on {target.name}: AUC {_num(ev.auc)}, Brier {ev.brier:.4f} "
        f"(average guess {ev.brier_baseline:.4f}), ECE {ev.ece:.4f}, rules AUC "
        f"{_num(result.rules_auc)}; gate "
        f"{'PASS' if result.gate.passed else 'FAIL'}; "
        f"{'activated' if activated else 'not activated'}"
    )
    return 0 if result.gate.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
