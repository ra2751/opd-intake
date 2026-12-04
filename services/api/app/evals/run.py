"""Run the T9 eval suite: every golden case end to end through the kiosk, judged, gated.

    cd services/api && uv run python -m app.evals.run                         # scripted, no cost
    cd services/api && uv run python -m app.evals.run --real --confirm-real-calls   # paid calls

Real mode uses the configured providers and stops early if spend passes --max-cost-inr.
Writes evals/reports/<date>-<sha>.md, the raw sessions (.json) and a hand-scoring sheet (.csv),
and one row per gate to app.eval_runs. Exit code: 0 all gates pass, 1 a gate failed,
2 the run could not complete (setup error or cost cap).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import math
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Final

from sqlalchemy import text

from app.agent.graph import ist_today
from app.config import LLMSettings, read_env
from app.db.session import make_engine, runtime_database_url
from app.evals import metrics as m
from app.evals.agreement import latest_scored_sheet
from app.evals.judge import JUDGE_MODEL, Judge
from app.evals.report import RunInfo, human_sample, render, write_human_csv
from app.evals.runner import (
    RunState,
    describe,
    dumps,
    holdout_cases,
    jobs_for,
    run_sessions,
    scripted_settings,
)
from app.evals.waivers import decide, load_waivers
from app.llm.gateway import Gateway, LLMError, priced_mock_completion
from app.questions.bank import REPO_ROOT
from app.questions.golden import evaluate_holdout, load_cases, load_holdout
from app.safety.rules import load_rules

REPORTS_DIR: Final[Path] = REPO_ROOT / "evals" / "reports"
DEFAULT_MAX_COST_INR: Final[float] = 60.0
DEFAULT_WORKERS: Final[int] = 4


def git_sha() -> str:
    sha = os.environ.get("GITHUB_SHA")
    if sha:
        return sha[:12]
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            capture_output=True, text=True, check=True, cwd=REPO_ROOT,
        ).stdout.strip()  # fmt: skip
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], capture_output=True, text=True, cwd=REPO_ROOT
        ).stdout.strip()
        return f"{sha}+dirty" if dirty else sha
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


async def _scripted_judge_reply(**kwargs: object) -> object:
    """No-cost judge stand-in: every question scores 5, every summary is faithful."""
    import json

    messages = kwargs["messages"]
    assert isinstance(messages, list)
    payload = json.loads(messages[1]["content"])
    if "summary" in payload:
        reply = {"faithful": True, "unsupported": [], "reason": "scripted"}
    else:
        reply = {
            "scores": [
                {"index": q["index"], "score": 5, "reason": "scripted"}
                for q in payload["questions"]
            ]
        }
    return await priced_mock_completion(str(kwargs["model"]), messages, json.dumps(reply))


JUDGE_TIMEOUT_S: Final[float] = 30.0  # the judge is not on the kiosk path; long replies are fine


def make_judge(real: bool) -> Judge:
    if real:
        return Judge(Gateway(replace(LLMSettings.from_env(), timeout_s=JUDGE_TIMEOUT_S)))
    return Judge(Gateway(scripted_settings(), completion_fn=_scripted_judge_reply))


async def judge_all(judge: Judge, records: list[m.SessionRecord], workers: int) -> int:
    """Judge the first run of every case. Returns the number of failed judge calls."""
    failures = 0
    semaphore = asyncio.Semaphore(workers)

    async def one(record: m.SessionRecord) -> None:
        nonlocal failures
        async with semaphore:
            try:
                record.relevance = await judge.relevance(record)
            except LLMError as exc:
                failures += 1
                print(f"  judge (relevance) failed for {record.case_id}: {type(exc).__name__}")
            try:
                record.faithfulness = await judge.faithfulness(record)
            except LLMError as exc:
                failures += 1
                print(f"  judge (faithfulness) failed for {record.case_id}: {type(exc).__name__}")
            record.code_faithfulness = m.code_faithfulness(record)

    await asyncio.gather(*(one(r) for r in m.first_runs(records)))
    return failures


async def save_eval_runs(owner_url: str, sha: str, gates: list[m.Gate]) -> None:
    engine = make_engine(owner_url)
    try:
        async with engine.begin() as conn:
            for g in gates:
                await conn.execute(
                    text(
                        "INSERT INTO app.eval_runs (git_sha, metric, value, threshold, passed) "
                        "VALUES (:sha, :metric, :value, :threshold, :passed)"
                    ),
                    {
                        "sha": sha,
                        "metric": g.key,
                        "value": math.nan if g.value is None else g.value,
                        "threshold": g.threshold,
                        "passed": g.passed,
                    },
                )
    finally:
        await engine.dispose()


async def run(args: argparse.Namespace) -> int:
    owner = read_env("TEST_DATABASE_URL")
    if owner is None:
        print("TEST_DATABASE_URL is not set (the local database the eval runs on)")
        return 2
    runtime = runtime_database_url()
    cases = load_cases()
    if args.cases:
        wanted = set(args.cases.split(","))
        cases = [c for c in cases if c.case_id in wanted]
    if args.limit:
        cases = cases[: args.limit]
    settings = LLMSettings.from_env() if args.real else scripted_settings()
    judge = make_judge(args.real)
    jobs = jobs_for(cases, consistency=not args.no_consistency)
    # Fair check: the 30 held-out complaints, once each, scored for relevance only (no gate).
    held = [] if args.no_holdout else holdout_cases()
    jobs += [(h, 0) for h in held]
    state = RunState(max_cost_inr=args.max_cost_inr)
    print(f"eval: {len(cases)} cases, {len(jobs)} sessions, providers "
          f"{'REAL (paid)' if args.real else 'scripted (no cost)'}, workers {args.workers}, "
          f"cost cap Rs {args.max_cost_inr}")  # fmt: skip
    started = time.perf_counter()
    engine = make_engine(runtime)
    try:
        await run_sessions(
            [*cases, *held], jobs, runtime_url=runtime, owner_url=owner, engine=engine,
            real=args.real, workers=args.workers, state=state,
            progress=lambda r: print(f"  {describe(r)}", flush=True),
        )  # fmt: skip
    finally:
        await engine.dispose()
    every = sorted(state.records, key=lambda r: (r.run, r.case_id))
    print(f"sessions done: {len(every)}, spent Rs {state.spent_inr:.2f}; judging ...")
    judge_failures = await judge_all(judge, every, args.workers)
    records = [r for r in every if r.group != "holdout"]  # gates use the golden set only
    held_records = [r for r in every if r.group == "holdout"]

    gates = m.evaluate_gates(m.gate_values(records), m.load_thresholds())
    decisions = decide(gates, load_waivers(), ist_today(), _scoped(records))
    holdout = evaluate_holdout(load_holdout(), load_rules())
    sha = git_sha()
    # Date and time in the name, so a rerun on the same commit never overwrites an earlier report.
    stem = f"{datetime.now().strftime('%Y-%m-%d-%H%M')}-{'real' if args.real else 'scripted'}-{sha}"
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    human_rows = human_sample(records)
    human_csv = out_dir / f"{stem}-human-scoring.csv"
    write_human_csv(human_rows, human_csv)
    info = RunInfo(
        date=datetime.now().strftime("%Y-%m-%d %H:%M"),
        git_sha=sha,
        mode="real" if args.real else "scripted",
        primary_model=settings.primary_model,
        fallback_model=settings.fallback_model,
        judge_model=JUDGE_MODEL,
        session_cost_inr=state.spent_inr,
        judge_cost_inr=judge.cost_inr,
        judge_calls=judge.calls,
        duration_s=time.perf_counter() - started,
        aborted=state.aborted,
        cases=len(cases),
        sessions=len(every),
    )
    report_path = out_dir / f"{stem}.md"
    report_path.write_text(
        render(
            info, records, decisions, holdout, human_rows, human_csv.name, held_records,
            prior_agreement=latest_scored_sheet(out_dir, exclude=human_csv),
        ),
        encoding="utf-8",
    )  # fmt: skip
    (out_dir / f"{stem}-sessions.json").write_text(dumps(every), encoding="utf-8")
    await save_eval_runs(owner, sha, gates)

    print()
    for d in decisions:
        g = d.gate
        sign = ">=" if g.direction == "min" else "<="
        value = "n/a" if g.value is None else f"{g.value:.3f}"
        status = "PASS" if g.passed else ("WAIVED" if d.waiver else "FAIL")
        extra = "" if g.passed else f" - {d.note}"
        print(f"  {status}  {g.label}: {value} (gate {sign} {g.threshold}){extra}")
    print(f"  holdout FA rate (reported, not gated): {holdout.false_alarm_rate:.1%}")
    held_scores = m.relevance_scores(held_records)
    if held_scores:
        print(f"  holdout relevance (reported, not gated): average "
              f"{sum(held_scores) / len(held_scores):.2f}, lowest {min(held_scores)}, "
              f"{len(held_scores)} questions over {len(held_records)} sessions")  # fmt: skip
    print(f"total eval cost Rs {state.spent_inr + judge.cost_inr:.2f}; report {report_path}")
    if state.aborted or judge_failures:
        print(f"run incomplete: {state.aborted or f'{judge_failures} judge calls failed'}")
        return 2 if state.aborted else 1
    # Deploy proceeds only if every gate passed or has an active waiver (docs/waivers.md).
    return 0 if all(d.ok for d in decisions) else 1


def _scoped(records: list[m.SessionRecord]) -> Callable[[str, str], float | None]:
    """A gate's value on the clear cases alone (the check a `scope: vague` waiver needs)."""

    def value(key: str, scope: str) -> float | None:
        subset = [r for r in records if scope != "clear" or r.group in m.CLEAR_GROUPS]
        return m.gate_values(subset).get(key)

    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--real", action="store_true", help="use the real providers (paid)")
    parser.add_argument("--confirm-real-calls", action="store_true", help="required with --real")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--max-cost-inr", type=float, default=DEFAULT_MAX_COST_INR)
    parser.add_argument("--limit", type=int, help="only the first N golden cases")
    parser.add_argument("--cases", help="comma-separated case ids")
    parser.add_argument("--no-consistency", action="store_true", help="skip the 3-run check")
    parser.add_argument("--no-holdout", action="store_true", help="skip holdout relevance")
    parser.add_argument("--out-dir", default=str(REPORTS_DIR))
    args = parser.parse_args()
    if args.real and not args.confirm_real_calls:
        print("refusing: --real makes paid calls; add --confirm-real-calls")
        return 2
    # LiteLLM queues a (no-op here) success callback on one shared worker; with one API server
    # thread per eval worker it sees several event loops and asyncio logs "Task was destroyed".
    # Harmless: the eval reads nothing from those callbacks.
    logging.getLogger("asyncio").setLevel(logging.CRITICAL)
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
