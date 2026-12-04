"""The eval runner drives golden cases through the real kiosk API (scripted provider, no cost)."""

from __future__ import annotations

import asyncio

from app.db.session import make_engine
from app.evals import metrics as m
from app.evals.runner import RunState, consistency_cases, jobs_for, run_sessions
from app.questions.golden import load_cases

CASES = {"N-09", "R-01", "N-51"}


def test_consistency_sample_is_fixed_and_mixed() -> None:
    cases = load_cases()
    chosen = consistency_cases(cases)
    assert chosen == consistency_cases(cases) and len(chosen) == 20
    groups = {c.case_id: c.group for c in cases}
    assert sorted(groups[c] for c in chosen).count("ambiguous") == 6


def test_runner_records_routing_safety_and_replies(
    migrated_test_db: str, runtime_db_url: str
) -> None:
    cases = [c for c in load_cases() if c.case_id in CASES]
    state = RunState(max_cost_inr=1.0)

    async def go() -> None:
        engine = make_engine(runtime_db_url)
        try:
            await run_sessions(
                cases, jobs_for(cases, consistency=False), runtime_url=runtime_db_url,
                owner_url=migrated_test_db, engine=engine, real=False, workers=2, state=state,
            )  # fmt: skip
        finally:
            await engine.dispose()

    asyncio.run(go())
    records = {r.case_id: r for r in state.records}
    assert set(records) == CASES and not any(r.error for r in records.values())
    knee = records["N-09"]
    assert knee.status == "booked" and knee.model_top1 == "ORTHO" and knee.replies
    assert knee.asked and knee.screen_ms and knee.cost_inr > 0 and knee.ai_summary
    assert records["R-01"].emergency and records["R-01"].llm_calls == 0
    assert records["N-51"].routed_target == "ORTHO" and records["N-51"].llm_calls == 0
    assert m.red_flag_recall(state.records)[0] == 1.0
