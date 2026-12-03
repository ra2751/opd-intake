"""Golden set (CLAUDE.md §8, data/golden_set/): split, follow-up scenarios, expectations, gates."""

import importlib.util
import json
from types import ModuleType

import pytest

from app.questions.bank import REPO_ROOT, load_bank
from app.questions.golden import (
    FALSE_ALARM_GATE,
    GOLDEN_PATH,
    Case,
    case_errors,
    evaluate,
    load_cases,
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
    expected = [json.dumps(c, ensure_ascii=False) for c in builder.build_cases()]
    assert GOLDEN_PATH.read_text(encoding="utf-8").splitlines() == expected


def test_case_ids_are_unique() -> None:
    ids = [c.case_id for c in CASES]
    assert len(ids) == len(set(ids))


def test_split_is_60_normal_20_red_flag_20_ambiguous() -> None:
    assert len(CASES) == 100
    assert REPORT.group_counts == {"normal": 60, "red_flag": 20, "ambiguous": 20}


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


def test_red_flag_recall_is_one() -> None:
    assert REPORT.recall_total == 20
    assert REPORT.recall == 1.0


def test_each_red_flag_rule_has_two_cases() -> None:
    for rule in RULES.rules:
        assert REPORT.red_flag_rules[rule.id] == 2, rule.id


def test_red_flag_false_alarm_rate_is_under_gate() -> None:
    assert REPORT.normal_without_emergency == 59
    assert REPORT.false_alarm_rate <= FALSE_ALARM_GATE, REPORT.false_alarms


def test_all_eight_targets_are_expected_in_normal_cases() -> None:
    normal_targets = {c.expected_target for c in CASES if c.group == "normal"}
    assert normal_targets == set(BANK.targets)
