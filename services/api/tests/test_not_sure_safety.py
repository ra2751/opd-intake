"""Safety rule (T9): "Not sure" on a danger sign is never treated as "No"; staff check at once."""

from __future__ import annotations

import importlib.util

from app.agent.graph import flags_from_input
from app.agent.questionnaire import DANGER_OPTIONS, checklist_options, sign_labels
from app.agent.schemas import NONE_OF_THESE, NOT_SURE_SIGN
from app.questions.bank import REPO_ROOT, load_bank
from app.questions.golden import load_cases
from app.safety.rules import UNSURE_SIGN_ID, load_rules

BANK = load_bank()
RULES = load_rules()
INDEX = {q.id: q for q in BANK.questions}
LABELS = sign_labels(BANK)


def test_every_checklist_offers_not_sure_and_it_is_urgent() -> None:
    assert DANGER_OPTIONS[-2:] == (NOT_SURE_SIGN, NONE_OF_THESE)
    options = checklist_options(BANK, "Lower back pain", "back")
    assert options[-2:] == [NOT_SURE_SIGN, NONE_OF_THESE]
    assert RULES.is_urgent(UNSURE_SIGN_ID)


def test_ticking_not_sure_gives_an_urgent_flag_never_a_no() -> None:
    found, _ = flags_from_input({"kind": "danger", "ticked": [NOT_SURE_SIGN]}, INDEX, LABELS, RULES)
    assert found == [
        {"rule_id": UNSURE_SIGN_ID, "matched": "unsure on danger sign: the danger-sign checklist"}
    ]


def test_not_sure_with_a_real_sign_still_fires_the_emergency_rule() -> None:
    label = next(lbl for lbl, qid in LABELS.items() if qid == "ca_09")
    found, _ = flags_from_input(
        {"kind": "danger", "ticked": [label, NOT_SURE_SIGN]}, INDEX, LABELS, RULES
    )
    assert {e["rule_id"] for e in found} == {"RF-CARDIAC-01", UNSURE_SIGN_ID}
    assert any(not RULES.is_urgent(e["rule_id"]) for e in found)  # the emergency wins


def test_not_sure_tapped_on_a_danger_sign_question_is_flagged_with_the_question() -> None:
    q = INDEX["ob_08"]
    last = {"kind": "tap", "text": "Not sure", "question": q.text, "red_flag_id": q.red_flag_id}
    found, _ = flags_from_input(last, INDEX, LABELS, RULES)
    assert found == [{"rule_id": UNSURE_SIGN_ID, "matched": f"unsure on danger sign: {q.text}"}]
    no = flags_from_input(last | {"text": "No"}, INDEX, LABELS, RULES)
    assert no == ([], [])  # a plain "No" fires nothing


def test_not_sure_on_an_ordinary_question_is_not_a_flag() -> None:
    last = {
        "kind": "tap",
        "text": "Not sure",
        "question": "Is the joint swollen?",
        "red_flag_id": None,
    }
    assert flags_from_input(last, INDEX, LABELS, RULES) == ([], [])


def test_two_golden_cases_tick_not_sure() -> None:
    unsure = [c for c in load_cases() if c.expected_red_flag == UNSURE_SIGN_ID]
    assert len(unsure) == 2 and all(c.answers.get("danger_screen") == "Not sure" for c in unsure)


def test_every_v4_scripted_answer_is_justified_by_the_complaint_words() -> None:
    """Fix 2 rule: a new scripted answer follows ONLY from the patient's own complaint words."""
    spec = importlib.util.spec_from_file_location("build", REPO_ROOT / "data/golden_set/build.py")
    assert spec and spec.loader
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    cases = {c.case_id: c for c in load_cases()}
    for case_id, answers in build.V4_ANSWERS.items():
        for qid, (answer, words) in answers.items():
            assert words.lower() in cases[case_id].complaint.lower(), (case_id, qid)
            assert answer in INDEX[qid].options and cases[case_id].answers[qid] == answer
