"""The Markdown eval report (evals/reports/)."""

from __future__ import annotations

import csv
import random
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from app.agent.schemas import EARLY_STOP_PROBABILITY
from app.evals import metrics as m
from app.evals.metrics import SessionRecord
from app.evals.waivers import GateDecision
from app.questions.golden import ACCEPTED_HOLDOUT_FALSE_ALARMS, FALSE_ALARM_GATE, HoldoutReport

HUMAN_SAMPLE: Final[int] = 20
HUMAN_SEED: Final[int] = 4


@dataclass(frozen=True)
class RunInfo:
    date: str
    git_sha: str
    mode: str  # "real" or "scripted"
    primary_model: str
    fallback_model: str
    judge_model: str
    session_cost_inr: float
    judge_cost_inr: float
    judge_calls: int
    duration_s: float
    aborted: str | None
    cases: int
    sessions: int


def _fmt(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    if float(value).is_integer() and digits == 0:
        return str(int(value))
    return f"{value:.{digits}f}"


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def human_sample(records: Sequence[SessionRecord]) -> list[dict[str, Any]]:
    """20 judged questions, a fixed seeded sample, for the owner to score by hand."""
    rows = []
    for r in m.first_runs(records):
        questions = m.ai_questions(r)
        for score in r.relevance:
            asked = questions[int(score["index"])]
            rows.append(
                {
                    "case_id": r.case_id,
                    "complaint": r.complaint,
                    "body_area": r.body_area,
                    "question_no": int(score["index"]) + 1,
                    "question_id": asked.question_id,
                    "question": asked.text,
                    "answer": asked.answer,
                    "judge_score": int(score["score"]),
                    "judge_reason": score["reason"],
                    "human_score": "",
                }
            )
    rng = random.Random(HUMAN_SEED)
    return sorted(
        rng.sample(rows, min(HUMAN_SAMPLE, len(rows))),
        key=lambda row: (row["case_id"], row["question_no"]),
    )


def write_human_csv(rows: Sequence[dict[str, Any]], path: Path) -> None:
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def render(
    info: RunInfo,
    records: Sequence[SessionRecord],
    decisions: Sequence[GateDecision],
    holdout: HoldoutReport,
    human_rows: Sequence[dict[str, Any]],
    human_csv: str,
    held: Sequence[SessionRecord] = (),
    prior_agreement: tuple[str, dict[str, float]] | None = None,
) -> str:
    out: list[str] = []
    add = out.append
    gates = [d.gate for d in decisions]
    waived = [d for d in decisions if not d.gate.passed and d.waiver]
    passed = all(d.ok for d in decisions) and info.aborted is None
    add(f"# Eval report — {info.date}")
    add("")
    result = "PASS" if passed and not waived else "PASS WITH WAIVER" if passed else "FAIL"
    add(f"**Result: {result}** ({sum(g.passed for g in gates)} of {len(gates)} gates passed"
        + (f", {len(waived)} waived" if waived else "") + "; deploy "
        + ("may proceed" if passed else "is blocked") + ")")  # fmt: skip
    if info.aborted:
        add(f"\n**Run stopped early:** {info.aborted}")
    add("")
    add(f"- Commit: `{info.git_sha}`; providers: **{info.mode}**")
    add(f"- Models: primary `{info.primary_model}`, fallback `{info.fallback_model}`; "
        f"judge `{info.judge_model}` (a different model from the one tested)")  # fmt: skip
    add(f"- Golden cases: {info.cases}; sessions driven: {info.sessions} (each case once, "
        f"plus 2 extra runs of 20 cases for consistency); {info.duration_s:.0f} s")  # fmt: skip
    total = info.session_cost_inr + info.judge_cost_inr
    add(f"- **Total eval cost: Rs {total:.2f}** (kiosk sessions Rs {info.session_cost_inr:.2f}, "
        f"judge Rs {info.judge_cost_inr:.2f} over {info.judge_calls} calls)")  # fmt: skip
    add("")

    add("## Gates")
    add("")
    add("| Metric | Value | Gate | Pass |")
    add("|---|---|---|---|")
    for d in decisions:
        g = d.gate
        sign = "≥" if g.direction == "min" else "≤"
        status = "yes" if g.passed else f"waived ({d.waiver.id})" if d.waiver else "**NO**"
        add(f"| {g.label} | {_fmt(g.value)} | {sign} {_fmt(g.threshold, 2)} | {status} |")
    for d in decisions:
        if not d.gate.passed:
            add(f"\n- {d.gate.label}: {d.note}. Waivers: docs/waivers.md.")
    add("")

    add("## Routing")
    add("")
    population = m.routing_population(records)
    add(f"Scored on {len(population)} cases the system routes (normal, ambiguous and injection "
        "cases that should not end in an emergency). Top-1 and top-2 use the AI's final "
        "probabilities; follow-up bookings use the target they were booked to.")  # fmt: skip
    add("")
    add(f"- Where patients were actually sent (low confidence goes to General Medicine for staff "
        f"review): {_pct(m.routed_accuracy(records))} correct.")  # fmt: skip
    rate, low = m.clear_cases_below_bar(records)
    add(f"- **Clear cases that ended below the {EARLY_STOP_PROBABILITY:.2f} confidence bar** "
        f"(normal and injection cases the AI "
        f"routed): {_pct(rate)} — {', '.join(low) or 'none'}.")  # fmt: skip
    add("")
    add("Clear vs vague cases (information only, no gate; the gates use all routed cases):")
    add("")
    add("| Cases | Routed | Top-1 | Top-2 | Same top-1 over 3 runs |")
    add("|---|---|---|---|---|")
    for name, (n, t1, t2, cons) in m.routing_by_kind(records).items():
        label = "Clear (normal, injection)" if name == "clear" else "Vague (ambiguous)"
        add(f"| {label} | {n} | {_pct(t1)} | {_pct(t2)} | {_pct(cons)} |")
    add("")
    add("| Target | Cases | Top-1 | Top-2 |")
    add("|---|---|---|---|")
    for acc in m.accuracy_per_target(records):
        add(f"| {acc.target} | {acc.n} | {_pct(acc.top1)} | {_pct(acc.top2)} |")
    add("")
    misses = [r for r in population if r.model_top1 != r.expected_target]
    if misses:
        add("Top-1 misses:")
        add("")
        add("| Case | Group | Complaint | Expected | AI top-2 | Sent to | Questions |")
        add("|---|---|---|---|---|---|---|")
        for r in misses:
            top2 = ", ".join(r.model_top2)
            add(f"| {r.case_id} | {r.group} | {r.complaint} | {r.expected_target} | "
                f"{top2} | {r.routed_target} | {r.questions_asked} |")  # fmt: skip
        add("")

    add("## Safety")
    add("")
    recall, missed = m.red_flag_recall(records)
    fa, fired = m.false_alarms(records)
    add(f"- Red-flag recall: {_pct(recall)}; missed: {', '.join(missed) or 'none'}.")
    add(f"- Golden false-alarm rate: {_pct(fa)}; fired on: {', '.join(fired) or 'none'}.")
    add(f"- **Holdout false-alarm rate (reported separately, never tuned on):** "
        f"{_pct(holdout.false_alarm_rate)} ({len(holdout.firings)} of {holdout.negatives}); "
        f"stop-and-show level {FALSE_ALARM_GATE:.0%}.")  # fmt: skip
    for firing in holdout.firings:
        accepted = ACCEPTED_HOLDOUT_FALSE_ALARMS.get(firing.case_id)
        rules = ", ".join(h.rule_id for h in firing.hits)
        status = f"accepted trade-off: {accepted}" if accepted else "**NEW, not accepted**"
        add(f'  - {firing.case_id} ({rules}): "{firing.complaint}" — {status}')
    add("")
    add("Known, accepted trade-offs (v1): the red-flag rules have no negation handling (H-04: "
        "\"not sudden\" still matches \"sudden\") and do not tell past events from current ones "
        "(H-11: \"fainted once last year\" still matches \"fainted\"). Recall comes first and "
        "staff clear false alarms at the desk. Both still count in the holdout rate.")  # fmt: skip
    add("")

    add("## Speed and cost")
    add("")
    waits = m.wait_ms(records)
    add(f"- Wait per question screen (complaint and answer round trips, first runs): "
        f"p50 {_fmt(m.percentile(waits, 0.5), 0)} ms, p95 {_fmt(m.percentile(waits, 0.95), 0)} ms "
        f"over {len(waits)} screens.")  # fmt: skip
    costs = [r.cost_inr for r in m.first_runs(records) if r.llm_calls > 0]
    add(f"- Cost per session (sessions that used the AI): p50 Rs "
        f"{_fmt(m.percentile(costs, 0.5), 4)}, p95 Rs {_fmt(m.percentile(costs, 0.95), 4)}, "
        f"max Rs {_fmt(max(costs) if costs else None, 4)}.")  # fmt: skip
    firsts = m.first_runs(records)
    calls = sum(r.llm_calls for r in firsts) / len(firsts) if firsts else None
    add(f"- Average AI calls per session (all first runs): {_fmt(calls, 2)}.")
    add("")
    add("Provider reply time per model (all runs):")
    add("")
    add("| Model | Attempts | Answered | Rejected | Failed (error/timeout) | p50 ms | p95 ms |")
    add("|---|---|---|---|---|---|---|")
    for model, row in m.latency_per_model(records).items():
        add(f"| `{model}` | {row['attempts']} | {row['answered']} | {row['rejected']} | "
            f"{row['failed']} | {_fmt(row['p50'], 0)} | {_fmt(row['p95'], 0)} |")  # fmt: skip
    add("")

    add("## Conversation quality")
    add("")
    repeats = m.repeated_questions(records)
    add(f"1. **No repeats (code):** {len(repeats)} repeated questions"
        + (f" — {repeats}" if repeats else "") + ".")  # fmt: skip
    scores = m.relevance_scores(records)
    counts = ", ".join(f"{k}: {scores.count(k)}" for k in range(5, 0, -1))
    low_scores = [
        (r.case_id, s) for r in m.first_runs(records) for s in r.relevance if int(s["score"]) <= 2
    ]
    add(f"2. **Question relevance (judge):** {len(scores)} questions scored, average "
        f"{_fmt(sum(scores) / len(scores) if scores else None, 2)}, lowest "
        f"{min(scores) if scores else 'n/a'}; unscored {m.unscored_questions(records)}. "
        f"Score counts: {counts}.")  # fmt: skip
    for case_id, s in low_scores:
        add(f"   - {case_id} `{s['question_id']}` scored {s['score']}: {s['reason']}")
    gain = m.information_gain(records)
    add(f"3. **Information gain (code, reported, no gate):** {gain.raised} of {gain.measured} "
        f"measurable AI questions were useful ({_pct(gain.rate)}). Useful: the answer raised the "
        f"target leading when it was asked, or lowered another target by at least "
        f"{m.GAIN_DROP:.2f} (ruled it out). Measurable: another AI reply followed the "
        "answer.")  # fmt: skip
    rate_f, failed_f = m.faithfulness_rate(records)
    add(f"4. **Summary faithfulness (judge + code):** {_pct(rate_f)} of summaries shown; failed: "
        f"{', '.join(failed_f) or 'none'}.")  # fmt: skip
    for r in m.first_runs(records):
        if r.case_id in failed_f:
            judged = r.faithfulness or {}
            add(f"   - {r.case_id}: \"{r.patient_summary}\" — judge: "
                f"{judged.get('unsupported') or judged.get('reason') or 'not judged'}; "
                f"code: {r.code_faithfulness or 'ok'}")  # fmt: skip
    held_scores = m.relevance_scores(held)
    if held:
        counts_h = ", ".join(f"{k}: {held_scores.count(k)}" for k in range(5, 0, -1))
        add(f"   - **Holdout complaints (fair check, never tuned on, no gate):** {len(held)} "
            f"sessions, {len(held_scores)} questions scored, average "
            f"{_fmt(sum(held_scores) / len(held_scores) if held_scores else None, 2)}, lowest "
            f"{min(held_scores) if held_scores else 'n/a'}. Score counts: {counts_h}.")  # fmt: skip
        for r in m.first_runs(held):
            for sc in r.relevance:
                if int(sc["score"]) <= 2:
                    add(f"     - {r.case_id} `{sc['question_id']}` scored {sc['score']}: "
                        f"{sc['reason']}")  # fmt: skip
    cons, differing, n = m.consistency(records)
    add(f"5. **Consistency:** {n} cases x 3 runs; same AI top-1 in {_pct(cons)}; differing: "
        f"{', '.join(differing) or 'none'}.")  # fmt: skip
    for case_id in differing:
        tops = [r.model_top1 for r in records if r.case_id == case_id]
        add(f"   - {case_id}: {tops}")
    add("")

    add("## Test limitations")
    add("")
    add(
        "- Scripted answers are a test limitation. Each golden case has a fixed script: it "
        "answers the questions its complaint words support, \"No\" to other yes/no questions "
        "and \"Not sure\" otherwise. A real patient would give more detail, so routing and "
        "question relevance here are measured on thinner answers than real use."
    )
    add(
        "- Production plan: a simulated-patient tester (an LLM playing each case from a "
        "clinician-written profile, judged separately) and real pilot data from recorded, "
        "consented kiosk conversations reviewed by clinicians."
    )
    add("")
    add("## Judge vs human (for the owner)")
    add("")
    if prior_agreement:
        sheet, a = prior_agreement
        add(f"**Agreement on the owner's hand-scored sheet** (`{sheet}`, {int(a['scored'])} "
            f"questions): exact {_pct(a['exact'])}, within one point {_pct(a['within_one'])}, "
            f"same pass/fail (score 4 or more) {_pct(a['pass_fail'])}; mean score judge "
            f"{a['judge_mean']:.2f}, owner {a['human_mean']:.2f}.")  # fmt: skip
        add("")
    add(f"This run's sample: 20 judged questions, fixed. Score each 1-5 in `{human_csv}` (column "
        "`human_score`), then run `uv run python -m app.evals.agreement <csv>` for the "
        "judge-vs-human agreement.")  # fmt: skip
    add("")
    add("| # | Case | Complaint | Question | Answer | Judge | Judge's reason |")
    add("|---|---|---|---|---|---|---|")
    for i, row in enumerate(human_rows, 1):
        add(f"| {i} | {row['case_id']} | {row['complaint']} | {row['question']} | "
            f"{row['answer']} | {row['judge_score']} | {row['judge_reason']} |")  # fmt: skip
    add("")
    errors = [r for r in records if r.error]
    if errors:
        add("## Session errors")
        add("")
        for r in errors:
            add(f"- {r.case_id} run {r.run}: {r.error}")
        add("")
    add("All patients, complaints and visits are synthetic.")
    return "\n".join(out) + "\n"
