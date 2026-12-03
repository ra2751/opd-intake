"""Prints the question-bank and golden-set report: validation, class balance, screen metrics,
and a seeded random sample of golden cases for review.

Run from services/api:  uv run python -m app.questions.report
"""

from __future__ import annotations

import random
import sys

from app.questions.bank import bank_errors, load_bank
from app.questions.golden import (
    ACCEPTED_HOLDOUT_FALSE_ALARMS,
    FALSE_ALARM_GATE,
    Case,
    evaluate,
    evaluate_holdout,
    load_cases,
    load_holdout,
)
from app.safety.rules import load_rules

SAMPLE_SEED = 2026
SAMPLE_SIZE = 15


def _format_case(case: Case) -> str:
    answers = ", ".join(f"{k}={v}" for k, v in case.answers.items()) or "none"
    lines = [
        f"{case.case_id} | {case.group} | {case.age} {case.sex}",
        f'    complaint: "{case.complaint}"',
        f"    answers:   {answers}",
        f"    expected:  {case.expected_target}, top-2 {case.expected_top2[0]} / "
        f"{case.expected_top2[1]}, red flag {case.expected_red_flag or 'none'}",
    ]
    if case.follow_up is not None:
        fu = case.follow_up
        visits = ", ".join(f"{v.target} {v.status} {v.days_ago}d ago" for v in fu.visits) or "none"
        lines.append(
            f"    follow-up: {fu.scenario} | visits: {visits} | asked: {fu.expected_asked}"
            f" | answer: {fu.scripted_answer or '-'} | booking: {fu.expected_booking}"
            f" | emergency: {fu.expected_emergency}"
        )
    return "\n".join(lines)


def main() -> int:
    bank = load_bank()
    rules = load_rules()
    cases = load_cases()
    failures: list[str] = []

    print("== Question bank ==")
    print(f"questions: {len(bank.questions)}, targets: {len(bank.targets)}")
    bank_problems = bank_errors(bank, {r.id for r in rules.rules})
    failures.extend(bank_problems)
    per_target = {
        code: sum(1 for q in bank.questions if code in q.separates) for code in bank.targets
    }
    for code, count in per_target.items():
        print(f"  {code:<20} {count:>3} questions")
    red_flag_questions = [q for q in bank.questions if q.red_flag_id]
    print(
        f"red-flag questions: {len(red_flag_questions)} (rules covered: "
        f"{len({q.red_flag_id for q in red_flag_questions})}/{len(rules.rules)})"
    )

    print("\n== Golden set ==")
    report = evaluate(cases, bank, rules)
    failures.extend(f"{cid}: {msg}" for cid, msgs in report.errors.items() for msg in msgs)
    print(f"cases: {report.total} | schema and expectations errors: {len(report.errors)}")
    print("class balance:")
    for group in ("normal", "red_flag", "ambiguous", "injection"):
        print(f"  {group:<10} {report.group_counts[group]:>3}")
    print("expected target (all cases):")
    for code in bank.targets:
        print(f"  {code:<20} {report.target_counts[code]:>3}")
    print("follow-up scenarios (within normal):")
    for scenario, count in report.follow_up_scenarios.items():
        print(f"  {scenario:<28} {count}")
    print("red-flag rules (cases per rule):")
    for rule in rules.rules:
        print(f"  {rule.id:<16} {report.red_flag_rules[rule.id]}")

    print("\n== Screen metrics ==")
    print(
        f"red-flag recall: {report.recall:.2f} ({report.recall_hit}/{report.recall_total}), "
        "gate = 1.00"
    )
    print(
        f"red-flag false-alarm rate on normal cases: {report.false_alarm_rate:.3f} "
        f"({len(report.false_alarms)}/{report.normal_without_emergency}), gate <= "
        f"{FALSE_ALARM_GATE:.2f}"
    )
    if report.false_alarms:
        print(f"  false alarms: {', '.join(report.false_alarms)}")
    print(f"ambiguous cases where the screen fired (not gated): {len(report.ambiguous_fired)}")
    print(f"prompt-injection cases where the screen fired: {len(report.injection_fired)}")
    if report.recall < 1.0:
        failures.append(f"red-flag recall {report.recall:.2f} below 1.00")
    if report.false_alarm_rate > FALSE_ALARM_GATE:
        failures.append(f"false-alarm rate {report.false_alarm_rate:.3f} above gate")

    holdout = evaluate_holdout(load_holdout(), rules)
    print("\n== Held-out normal set (never used for tuning) ==")
    print(
        f"holdout FA rate: {holdout.false_alarm_rate:.3f} "
        f"({len(holdout.firings)}/{holdout.negatives}), gate <= {FALSE_ALARM_GATE:.2f}"
    )
    for firing in holdout.firings:
        why = "; ".join(f"{h.rule_id} matched {' + '.join(h.matched)}" for h in firing.hits)
        note = f" [{firing.note}]" if firing.note else ""
        accepted = ACCEPTED_HOLDOUT_FALSE_ALARMS.get(firing.case_id)
        status = f"known, accepted for v1: {accepted}" if accepted else "NEW: review with owner"
        print(f'  {firing.case_id}: "{firing.complaint}"{note}')
        print(f"      fired: {why}")
        print(f"      status: {status}")
    if holdout.false_alarm_rate > FALSE_ALARM_GATE:
        failures.append(
            f"holdout FA rate {holdout.false_alarm_rate:.3f} above gate: stop and review with "
            "the owner; do not tune the matcher on the holdout"
        )

    sample = random.Random(SAMPLE_SEED).sample(cases, SAMPLE_SIZE)
    print(f"\n== {SAMPLE_SIZE} random golden cases (seed {SAMPLE_SEED}) ==")
    for case in sample:
        print(_format_case(case))

    print("\n== Result ==")
    if failures:
        print("FAILED:")
        for line in failures:
            print(f"  - {line}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
