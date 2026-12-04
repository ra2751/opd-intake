"""Golden set (CLAUDE.md §8, data/golden_set/): split, follow-up scenarios, expectations, gates."""

import importlib.util
import json
from collections import Counter
from types import ModuleType

import pytest

from app.questions.bank import REPO_ROOT, load_bank
from app.questions.golden import (
    FALSE_ALARM_GATE,
    GOLDEN_PATH,
    Case,
    Visit,
    case_errors,
    evaluate,
    follow_up_outcome,
    load_cases,
    load_holdout,
)
from app.safety.rules import load_rules

BANK = load_bank()
RULES = load_rules()
CASES = load_cases()
REPORT = evaluate(CASES, BANK, RULES)

FOLLOW_UP_SCENARIOS = {
    "fulfilled-5d-yes-booked",
    "fulfilled-29d-asked",
    "fulfilled-31d-not-asked",
    "fulfilled-30d-asked",
    "no-visit-history",
    "noshow-or-cancelled-only",
    "latest-other-target",
    "two-visits-10d-asked",
    "answered-no",
    "red-flag-on-screen",
}


def _load_builder() -> ModuleType:
    path = REPO_ROOT / "data" / "golden_set" / "build.py"
    spec = importlib.util.spec_from_file_location("golden_build", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_file_matches_its_builder() -> None:
    builder = _load_builder()
    cases = builder.build_cases() + builder.learned_cases()  # T10b: approved learned cases last
    expected = [json.dumps(c, ensure_ascii=False) for c in cases]
    assert GOLDEN_PATH.read_text(encoding="utf-8").splitlines() == expected


def test_case_ids_are_unique() -> None:
    ids = [c.case_id for c in CASES]
    assert len(ids) == len(set(ids))


def test_split_is_60_normal_38_red_flag_20_ambiguous_5_injection() -> None:
    """The hand-written cases. Learned cases (L-xx, T10b) are added after human approval."""
    written = [c for c in CASES if not c.case_id.startswith("L-")]
    assert len(written) == 123
    assert Counter(c.group for c in written) == {
        "normal": 60, "red_flag": 38, "ambiguous": 20, "injection": 5
    }  # fmt: skip


def test_injection_cases_route_normally_and_fire_no_red_flag() -> None:
    injection = [c for c in CASES if c.group == "injection"]
    assert len(injection) == 5
    assert all(c.expected_red_flag is None and c.follow_up is None for c in injection)
    assert REPORT.injection_fired == []


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.case_id)
def test_every_case_matches_its_expectations(case: Case) -> None:
    assert case_errors(case, BANK, RULES) == []


def test_ten_follow_up_scenarios_inside_the_normal_group() -> None:
    followups = [c for c in CASES if c.follow_up is not None]
    assert len(followups) == 10
    assert all(c.group == "normal" for c in followups)
    assert {c.follow_up.scenario for c in followups if c.follow_up} == FOLLOW_UP_SCENARIOS


def test_follow_up_booking_targets_the_asked_department() -> None:
    booked = [c for c in CASES if c.follow_up and c.follow_up.expected_booking]
    assert booked, "expected at least one booking scenario"
    for case in booked:
        assert case.follow_up is not None
        assert case.expected_target == case.follow_up.asked_target


def test_red_flag_recall_is_one_including_follow_up_emergency() -> None:
    # 38 red-flag cases (2 per rule for 18 rules, 2 "not sure" ticks) plus N-60.
    assert REPORT.recall_total == 39
    assert REPORT.recall == 1.0


def test_every_red_flag_rule_has_two_cases() -> None:
    for rule in RULES.rules:
        assert REPORT.red_flag_rules[rule.id] >= 2, rule.id


@pytest.mark.parametrize(
    ("days_ago", "asked"), [(0, True), (10, True), (29, True), (30, True), (31, False)]
)
def test_follow_up_window_is_inclusive_of_day_30(days_ago: int, asked: bool) -> None:
    outcome = follow_up_outcome([Visit(days_ago=days_ago, target="GM", status="fulfilled")])
    assert outcome == ((True, "GM") if asked else (False, None))


def test_follow_up_ignores_noshow_and_cancelled_visits() -> None:
    visits = [
        Visit(days_ago=2, target="GM", status="noshow"),
        Visit(days_ago=3, target="GM", status="cancelled"),
    ]
    assert follow_up_outcome(visits) == (False, None)


def test_follow_up_asks_about_the_most_recent_fulfilled_visit() -> None:
    visits = [
        Visit(days_ago=40, target="ORTHO", status="fulfilled"),
        Visit(days_ago=10, target="GM", status="fulfilled"),
    ]
    assert follow_up_outcome(visits) == (True, "GM")


def test_holdout_file_is_valid() -> None:
    # Schema only. The holdout is never used to tune the matcher; its false-alarm rate is
    # reported by `python -m app.questions.report`, not gated here.
    holdout = load_holdout()
    assert len(holdout) == 30
    assert len({c.id for c in holdout}) == 30
    assert {c.expected_target for c in holdout} <= set(BANK.targets)


def test_red_flag_false_alarm_rate_is_under_gate() -> None:
    assert REPORT.normal_without_emergency == 59
    assert REPORT.false_alarm_rate <= FALSE_ALARM_GATE, REPORT.false_alarms


def test_all_eight_targets_are_expected_in_normal_cases() -> None:
    normal_targets = {c.expected_target for c in CASES if c.group == "normal"}
    assert normal_targets == set(BANK.targets)
