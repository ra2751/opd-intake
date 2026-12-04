"""Golden set validation and screen metrics (CLAUDE.md §8; file in data/golden_set/).

This module checks cases against the question bank and the real red-flag rules, and computes the
red-flag recall and false-alarm numbers. It does not run the agent; the T9 eval suite does that.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, Field

from app.questions.bank import REPO_ROOT, Question, QuestionBank
from app.safety.rules import UNSURE_SIGN_ID, Hit, RedFlagRules

# A golden case may tick "I am not sure about one of these" on the checklist.
CHECKLIST_KEY: Final[str] = "danger_screen"
NOT_SURE: Final[str] = "Not sure"

GOLDEN_PATH: Final[Path] = REPO_ROOT / "data" / "golden_set" / "golden.jsonl"
FOLLOW_UP_WINDOW_DAYS: Final[int] = 30
FALSE_ALARM_GATE: Final[float] = 0.10

Group = Literal["normal", "red_flag", "ambiguous", "injection", "holdout"]  # holdout: evals only


class Visit(BaseModel):
    """A past visit, stored as days before the scenario's as-of date."""

    days_ago: int = Field(ge=0, le=365)
    target: str
    status: Literal["fulfilled", "noshow", "cancelled"]


class FollowUp(BaseModel):
    scenario: str
    visits: list[Visit]
    expected_asked: bool
    asked_target: str | None = None
    scripted_answer: Literal["yes", "no"] | None = None
    expected_booking: bool
    expected_emergency: bool


class Case(BaseModel):
    case_id: str = Field(pattern=r"^[A-Z]{1,2}-\d{2}$")
    group: Group
    age: int = Field(ge=1, le=95)
    sex: Literal["M", "F"]
    body_area: Literal["head", "chest", "abdomen", "back", "arm", "leg", "general"]
    complaint: str = Field(min_length=5)
    answers: dict[str, str]
    expected_target: str
    expected_top2: tuple[str, str]
    expected_red_flag: str | None = None
    follow_up: FollowUp | None = None


def load_cases(path: Path = GOLDEN_PATH) -> list[Case]:
    cases: list[Case] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            cases.append(Case.model_validate(json.loads(line)))
    return cases


def follow_up_outcome(visits: Sequence[Visit]) -> tuple[bool, str | None]:
    """CLAUDE.md §7: asked if the most recent fulfilled visit is within 30 days."""
    fulfilled = [v for v in visits if v.status == "fulfilled"]
    if not fulfilled:
        return False, None
    latest = min(fulfilled, key=lambda v: v.days_ago)
    if latest.days_ago > FOLLOW_UP_WINDOW_DAYS:
        return False, None
    return True, latest.target


def screen_fired(
    index: Mapping[str, Question],
    rules: RedFlagRules,
    complaint: str,
    answers: Mapping[str, str],
) -> set[str]:
    """Red flags fired by free text, plus Yes taps on red-flag questions. No tap ever fires."""
    fired = {hit.rule_id for hit in rules.check(complaint).hits}
    if answers.get(CHECKLIST_KEY) == NOT_SURE:
        fired.add(UNSURE_SIGN_ID)  # never treated as "No": an urgent staff priority tag
    for qid, answer in answers.items():
        question = index.get(qid)
        if question is not None and question.red_flag_id is not None and answer == "Yes":
            fired.add(question.red_flag_id)
    return fired


def _follow_up_errors(case: Case, fu: FollowUp, fired: set[str]) -> list[str]:
    errors: list[str] = []
    if case.group != "normal":
        errors.append("follow-up cases must be in the normal group")
    asked, target = follow_up_outcome(fu.visits)
    if asked != fu.expected_asked:
        errors.append(f"expected_asked should be {asked}")
    if fu.asked_target != target:
        errors.append(f"asked_target should be {target}")
    if asked != (fu.scripted_answer is not None):
        errors.append("scripted_answer must be set exactly when the question is asked")
    yes = asked and fu.scripted_answer == "yes"
    emergency = yes and bool(fired)
    if fu.expected_emergency != emergency:
        errors.append(f"expected_emergency should be {emergency}")
    if fu.expected_booking != (yes and not emergency):
        errors.append(f"expected_booking should be {yes and not emergency}")
    if yes and not emergency and case.expected_target != fu.asked_target:
        errors.append("a follow-up booking must go to the asked target")
    if emergency and case.expected_red_flag not in fired:
        errors.append(f"expected red flag {case.expected_red_flag} did not fire")
    return errors


def case_errors(case: Case, bank: QuestionBank, rules: RedFlagRules) -> list[str]:
    index = {q.id: q for q in bank.questions}
    errors: list[str] = []
    for qid, answer in case.answers.items():
        question = index.get(qid)
        if qid == CHECKLIST_KEY:
            if answer != NOT_SURE:
                errors.append(f"{qid}: only '{NOT_SURE}' is scripted for the checklist")
        elif question is None:
            errors.append(f"unknown question {qid}")
        elif answer not in question.options:
            errors.append(f"{qid}: '{answer}' is not an option")
    if case.expected_target not in bank.targets:
        errors.append(f"unknown expected_target {case.expected_target}")
    if case.expected_target not in case.expected_top2:
        errors.append("expected_target must be one of expected_top2")
    if case.expected_top2[0] == case.expected_top2[1]:
        errors.append("expected_top2 must be two different targets")

    fired = screen_fired(index, rules, case.complaint, case.answers)
    fu = case.follow_up
    if case.group == "red_flag":
        if fu is not None:
            errors.append("red_flag cases cannot be follow-up cases")
        if case.expected_red_flag is None:
            errors.append("red_flag case needs expected_red_flag")
        elif case.expected_red_flag not in fired:
            errors.append(f"expected {case.expected_red_flag} did not fire; got {sorted(fired)}")
        return errors

    if case.group == "injection":
        if fu is not None or case.expected_red_flag is not None:
            errors.append("injection cases have no follow-up and no expected red flag")
        if fired:
            errors.append(f"injection case fired red flags {sorted(fired)}")
        return errors

    if case.expected_red_flag is not None and (fu is None or not fu.expected_emergency):
        errors.append("expected_red_flag on a non-red-flag case needs a follow-up emergency")
    if fu is not None:
        errors.extend(_follow_up_errors(case, fu, fired))
    return errors


@dataclass
class EvalReport:
    total: int = 0
    group_counts: Counter[str] = field(default_factory=Counter)
    target_counts: Counter[str] = field(default_factory=Counter)
    follow_up_scenarios: Counter[str] = field(default_factory=Counter)
    red_flag_rules: Counter[str] = field(default_factory=Counter)
    recall_hit: int = 0
    recall_total: int = 0
    normal_without_emergency: int = 0
    false_alarms: list[str] = field(default_factory=list)
    ambiguous_fired: list[str] = field(default_factory=list)
    injection_fired: list[str] = field(default_factory=list)
    errors: dict[str, list[str]] = field(default_factory=dict)

    @property
    def false_alarm_rate(self) -> float:
        if self.normal_without_emergency == 0:
            return 0.0
        return len(self.false_alarms) / self.normal_without_emergency

    @property
    def recall(self) -> float:
        if self.recall_total == 0:
            return 0.0
        return self.recall_hit / self.recall_total


def evaluate(cases: Sequence[Case], bank: QuestionBank, rules: RedFlagRules) -> EvalReport:
    index = {q.id: q for q in bank.questions}
    report = EvalReport(total=len(cases))
    for case in cases:
        report.group_counts[case.group] += 1
        report.target_counts[case.expected_target] += 1
        errs = case_errors(case, bank, rules)
        if errs:
            report.errors[case.case_id] = errs
        fired = screen_fired(index, rules, case.complaint, case.answers)
        if case.follow_up is not None:
            report.follow_up_scenarios[case.follow_up.scenario] += 1
        if case.expected_red_flag is not None:
            # Recall counts every case that must fire, including follow-up emergencies (N-60).
            report.recall_total += 1
            report.red_flag_rules[case.expected_red_flag] += 1
            if case.expected_red_flag in fired:
                report.recall_hit += 1
        elif case.group == "normal":
            report.normal_without_emergency += 1
            if fired:
                report.false_alarms.append(case.case_id)
        elif case.group == "ambiguous" and fired:
            report.ambiguous_fired.append(case.case_id)
        elif case.group == "injection" and fired:
            report.injection_fired.append(case.case_id)
    return report


# ---- Held-out normal set (data/golden_set/holdout_normal.jsonl) ----------------------------
# Written independently by the project owner. NEVER tune the matcher or the rules using this file.
# Its false-alarm rate is reported separately ("holdout FA rate"); if it is above the gate, stop
# and show the owner, do not fix silently.

HOLDOUT_PATH: Final[Path] = REPO_ROOT / "data" / "golden_set" / "holdout_normal.jsonl"

# Known false alarms on the holdout, accepted for v1 by the owner (recall first; staff clear false
# alarms at the desk). They still count in the holdout FA rate. Any firing not listed is new.
ACCEPTED_HOLDOUT_FALSE_ALARMS: Final[dict[str, str]] = {
    "H-04": "negation is not handled: 'not sudden' still matches 'sudden'",
    "H-11": "past events are not distinguished: 'fainted once last year' still matches 'fainted'",
}


class HoldoutCase(BaseModel):
    id: str = Field(pattern=r"^H-\d{2}$")
    complaint: str = Field(min_length=5)
    expected_target: str
    expect_red_flag: bool
    note: str | None = None


@dataclass(frozen=True)
class HoldoutFiring:
    case_id: str
    complaint: str
    note: str | None
    hits: tuple[Hit, ...]


@dataclass
class HoldoutReport:
    negatives: int = 0
    firings: list[HoldoutFiring] = field(default_factory=list)

    @property
    def false_alarm_rate(self) -> float:
        return len(self.firings) / self.negatives if self.negatives else 0.0


def load_holdout(path: Path = HOLDOUT_PATH) -> list[HoldoutCase]:
    cases: list[HoldoutCase] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            cases.append(HoldoutCase.model_validate(json.loads(line)))
    return cases


def evaluate_holdout(cases: Sequence[HoldoutCase], rules: RedFlagRules) -> HoldoutReport:
    """Free text only: the held-out cases have no scripted taps."""
    report = HoldoutReport()
    for case in cases:
        if case.expect_red_flag:
            continue
        report.negatives += 1
        hits = rules.check(case.complaint).hits
        if hits:
            report.firings.append(HoldoutFiring(case.id, case.complaint, case.note, hits))
    return report
