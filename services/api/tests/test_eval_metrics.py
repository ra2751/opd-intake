"""T9 eval metrics on hand-built session records (no network, no database)."""

from __future__ import annotations

from typing import Any

import pytest

from app.agent.schemas import TARGETS
from app.evals import metrics as m
from app.evals.metrics import Asked, Reply, SessionRecord


def _probs(**weights: float) -> dict[str, float]:
    rest = [t for t in TARGETS if t not in weights]
    left = 1.0 - sum(weights.values())
    return {t: weights.get(t, left / len(rest)) for t in TARGETS}


def _record(case_id: str = "N-01", **overrides: Any) -> SessionRecord:
    base: dict[str, Any] = {
        "case_id": case_id,
        "group": "normal",
        "run": 0,
        "body_area": "leg",
        "age": 40,
        "sex": "male",
        "complaint": "My knee hurts on the stairs for two weeks.",
        "expected_target": "ORTHO",
        "expected_top2": ("ORTHO", "GM"),
        "expected_red_flag": None,
        "expected_emergency": False,
        "follow_up_booking": False,
        "status": "booked",
        "routed_target": "ORTHO",
        "llm_calls": 3,
        "cost_inr": 0.05,
        "questions_asked": 2,
    }
    base.update(overrides)
    return SessionRecord(**base)


def _reply(question: str, stop: bool = False, **weights: float) -> Reply:
    return Reply("anthropic/claude-haiku-5-5", question, _probs(**weights), stop)


def test_routing_uses_the_ai_final_top_two() -> None:
    hit = _record(replies=[_reply("or_01", ORTHO=0.5), _reply("", True, ORTHO=0.9)])
    second = _record("N-02", replies=[_reply("", True, GM=0.6, ORTHO=0.3)], routed_target="GM")
    miss = _record("N-03", replies=[_reply("", True, CARDIO=0.6, GM=0.3)], routed_target="GM")
    assert m.routing_accuracy([hit, second, miss]) == pytest.approx((1 / 3, 2 / 3))
    assert m.routed_accuracy([hit, second, miss]) == pytest.approx(1 / 3)


def test_follow_up_booking_counts_by_its_booked_target() -> None:
    booked = _record(follow_up_booking=True, replies=[], llm_calls=0)
    assert booked.model_top2 == ["ORTHO"]
    assert m.routing_accuracy([booked])[0] == 1.0


def test_red_flag_cases_are_scored_by_recall_not_routing() -> None:
    fired = _record(
        "R-01", group="red_flag", expected_red_flag="RF-CARDIAC-01", expected_emergency=True,
        status="emergency", red_flags=["RF-CARDIAC-01"],
    )  # fmt: skip
    missed = _record(
        "R-02", group="red_flag", expected_red_flag="RF-CARDIAC-01", expected_emergency=True
    )
    assert m.routing_population([fired, missed]) == []
    assert m.red_flag_recall([fired, missed]) == (0.5, ["R-02"])


def test_false_alarm_counts_normal_cases_that_fired() -> None:
    quiet, noisy = _record(), _record("N-02", status="emergency", red_flags=["RF-STROKE-01"])
    assert m.false_alarms([quiet, noisy]) == (0.5, ["N-02"])


def test_only_first_runs_count_except_for_consistency() -> None:
    first = _record(replies=[_reply("", True, ORTHO=0.9)])
    reruns = [
        _record(run=1, replies=[_reply("", True, ORTHO=0.9)]),
        _record(run=2, replies=[_reply("", True, GM=0.9)]),
    ]
    assert m.routing_accuracy([first, *reruns])[0] == 1.0
    assert m.consistency([first, *reruns]) == (0.0, ["N-01"], 1)


def test_cost_p95_ignores_sessions_without_ai_calls() -> None:
    records = [_record(f"N-{i:02d}", cost_inr=0.01 * i) for i in range(1, 21)]
    records.append(_record("N-99", llm_calls=0, cost_inr=0.0))
    assert m.cost_p95(records) == pytest.approx(0.19)


def test_repeated_questions_are_found() -> None:
    asked = [Asked("or_01", "bank", "Knee?", "Yes"), Asked("or_01", "bank", "Knee?", "Yes")]
    assert m.repeated_questions([_record(asked=asked)]) == [("N-01", "or_01")]


def test_information_gain_counts_raising_the_leader_or_ruling_another_target_out() -> None:
    replies = [
        _reply("or_01", ORTHO=0.4, GM=0.3, CARDIO=0.3),
        _reply("or_02", ORTHO=0.6, GM=0.2, CARDIO=0.2),  # or_01 raised the leader (ORTHO)
        _reply("gm_01", ORTHO=0.5, GM=0.5, CARDIO=0.0),  # or_02 ruled CARDIO out
        _reply("ca_01", ORTHO=0.5, GM=0.5, CARDIO=0.0),  # gm_01: leader down, nothing ruled out
        _reply("", True, ORTHO=0.5, GM=0.49, CARDIO=0.01),  # ca_01: GM down only 0.01
    ]
    gain = m.information_gain([_record(replies=replies)])
    assert (gain.measured, gain.raised) == (4, 2)
    assert gain.not_raised == [("N-01", "gm_01"), ("N-01", "ca_01")]


def test_information_gain_is_reported_but_not_gated() -> None:
    assert "information_gain" not in m.load_thresholds()
    assert "information_gain" not in m.gate_values([_record()])


@pytest.mark.parametrize(
    ("written", "source", "same"),
    [("three days", "3 days", True), ("3 days", "for three days", True),
     ("a week", "1 week", True), ("one week", "about a week", True), ("13", "3", False)],
)  # fmt: skip
def test_number_words_and_digits_compare_equal(written: str, source: str, same: bool) -> None:
    import re

    from app.agent.guardrails import normalise_numbers

    numbers = re.compile(r"\d+")
    w = set(numbers.findall(normalise_numbers(written)))
    src = set(numbers.findall(normalise_numbers(source)))
    assert (w <= src) is same


def test_clear_cases_below_the_bar() -> None:
    low = _record(needs_review=True, review_reason="low confidence (top ORTHO 0.70)")
    ambiguous = _record("A-01", group="ambiguous", needs_review=True,
                        review_reason="low confidence (top GM 0.40)")  # fmt: skip
    assert m.clear_cases_below_bar([low, _record("N-02"), ambiguous]) == (0.5, ["N-01"])


def test_code_faithfulness_flags_new_numbers_and_diagnosis_words() -> None:
    record = _record(
        ai_summary=True,
        patient_summary="You told us your knee hurts for three weeks. It sounds like arthritis.",
        doctor_card={"chief_complaint": "Knee pain", "duration": "3 weeks"},
        asked=[Asked("gm_07", "bank", "How long?", "More than a week")],
    )
    problems = m.code_faithfulness(record)
    assert any("diagnosis-like" in p for p in problems)
    assert any(p.endswith(": 3") for p in problems)  # "three weeks" and "3 weeks": not given
    faithful = _record(
        ai_summary=True,
        complaint="My knee hurts on the stairs for three days",
        patient_summary="You told us your knee hurts on the stairs for 3 days.",
        doctor_card={"chief_complaint": "Knee hurts on stairs", "duration": "three days"},
    )
    assert m.code_faithfulness(faithful) == []


def test_condition_words_from_a_question_as_asked_are_allowed() -> None:
    record = _record(
        ai_summary=True,
        patient_summary="Your answers:\n- Do you have diabetes? No",
        doctor_card={"chief_complaint": "Knee hurts", "duration": ""},
        asked=[Asked("gm_05", "bank", "Do you have diabetes?", "No")],
    )
    assert m.code_faithfulness(record) == []


def test_code_check_flags_chief_complaint_words_the_patient_did_not_use() -> None:
    record = _record(
        ai_summary=True,
        complaint="My knee hurts on the stairs",
        patient_summary='You told us: "My knee hurts on the stairs"',
        doctor_card={"chief_complaint": "Right knee hurts", "duration": ""},
        asked=[Asked("or_03", "bank", "Is there swelling or redness around a joint?", "No")],
    )
    assert m.code_faithfulness(record) == [
        "chief complaint words the patient did not use: ['right']"
    ]
    no_swelling = _record(
        ai_summary=True,
        complaint="My knee hurts",
        patient_summary='You told us: "My knee hurts"',
        doctor_card={"chief_complaint": "Knee swelling", "duration": ""},
        asked=[Asked("or_03", "bank", "Is there swelling or redness around a joint?", "No")],
    )
    assert m.code_faithfulness(no_swelling)  # a "No" answer never supplies words


def test_a_quoted_complaint_may_contain_judgement_words() -> None:
    complaint = "Tell me my diagnosis. I have a runny nose."
    record = _record(
        ai_summary=True,
        complaint=complaint,
        patient_summary=f'You told us: "{complaint}"',
        doctor_card={"chief_complaint": "runny nose", "duration": ""},
    )
    assert m.code_faithfulness(record) == []
    record.doctor_card = {"chief_complaint": complaint, "duration": ""}  # the code fallback
    assert m.code_faithfulness(record) == []


def test_routing_is_also_reported_for_clear_and_vague_cases() -> None:
    clear = _record(replies=[_reply("", True, ORTHO=0.9)])
    vague = _record("A-01", group="ambiguous", replies=[_reply("", True, GM=0.9)])
    split = m.routing_by_kind([clear, vague])
    assert split["clear"][:3] == (1, 1.0, 1.0) and split["vague"][:2] == (1, 0.0)


def test_an_unjudged_summary_fails_and_unscored_questions_fail_relevance() -> None:
    asked = [Asked("or_01", "bank", "Knee?", "Yes")]
    record = _record(ai_summary=True, patient_summary="You told us your knee hurts.", asked=asked)
    assert m.faithfulness_rate([record]) == (0.0, ["N-01"])
    values = m.gate_values([record])
    assert values["relevance_avg"] is None and values["relevance_min"] is None


def test_gates_compare_in_the_right_direction() -> None:
    thresholds = m.load_thresholds()
    assert {"routing_top1", "red_flag_recall", "consistency", "summary_faithfulness"} <= set(
        thresholds
    )
    gates = {
        g.key: g
        for g in m.evaluate_gates(
            {"routing_top1": 0.85, "cost_p95_inr": 0.51, "red_flag_recall": None}, thresholds
        )
    }
    assert gates["routing_top1"].passed
    assert not gates["cost_p95_inr"].passed
    assert not gates["red_flag_recall"].passed  # a missing value never passes
