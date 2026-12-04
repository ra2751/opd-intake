"""Facts the complaint already gives (T9): what the kiosk stops asking, and the safety rules."""

from __future__ import annotations

import pydantic
import pytest

from app.agent.facts import extract_facts, facts_for_prompt, known_question_ids
from app.agent.questionnaire import (
    DANGER_OPTIONS,
    DANGER_QUESTION_IDS,
    candidates,
    safety_question_ids,
)
from app.questions.bank import QuestionBank, load_bank

BANK = load_bank()


def _kinds(complaint: str) -> dict[str, str]:
    return {f.kind: f.phrase for f in extract_facts(complaint)}


def test_plain_facts_are_read_in_the_patients_own_words() -> None:
    facts = _kinds("My left knee hurts since 2 days, it came on suddenly.")
    assert facts == {"side": "left", "duration": "since 2 days", "body part": "knee",
                     "onset": "suddenly"}  # fmt: skip
    assert facts_for_prompt("Weak right arm since this morning") == [
        "side: right", "duration: since this morning"
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("complaint", "kind"),
    [
        ("Headache in the evenings, it is not sudden.", "onset"),
        ("It started maybe since yesterday, my knee hurts.", "duration"),
        ("Numb leg, not sure which side, left or right.", "side"),
        ("Pain since 3 days I think", "duration"),
        ("It did not come on suddenly", "onset"),
        ("Probably for 2 weeks, my back hurts", "duration"),
    ],
)
def test_the_extractor_errs_on_asking_when_a_fact_is_not_certain(complaint: str, kind: str) -> None:
    assert kind not in _kinds(complaint)


def test_started_this_morning_does_not_mean_sudden() -> None:
    facts = _kinds("My left leg feels heavy, started this morning.")
    assert "onset" not in facts and facts["duration"] == "started this morning"
    assert "st_02" not in known_question_ids(BANK, "My left leg feels heavy, started this morning.")


@pytest.mark.parametrize(
    ("complaint", "question", "known"),
    [
        ("My back and neck hurt since I slept wrong.", "ob_02", True),
        ("Stiffness in my legs and I fall when I turn around.", "nm_04", True),
        ("Shaking spells in my arms at night.", "sz_03", True),
        ("I bit my tongue after a blackout.", "sz_04", True),
        ("My knee hurts since 2 days.", "oj_02", True),  # duration fact: every "how long"
        ("My knee hurts since 2 days.", "hd_01", True),
        ("I have no fever but my body aches.", "fc_02", False),  # negated: ask anyway
        ("Maybe a little cough, not sure.", "fc_03", False),  # hedged: ask anyway
    ],
)
def test_answered_by_patterns_respect_negation_and_hedges(
    complaint: str, question: str, known: bool
) -> None:
    assert (question in known_question_ids(BANK, complaint)) is known


def test_safety_questions_are_never_marked_known_even_if_a_pattern_or_fact_matches() -> None:
    """Safety rule 1: the checklist always asks every danger sign."""
    data = BANK.model_dump()
    for q in data["questions"]:
        if q["red_flag_id"]:
            q["answered_by"] = r"\w+"  # a pattern that matches any complaint
    with pytest.raises(pydantic.ValidationError, match="never marked already answered"):
        QuestionBank.model_validate(data)
    data = BANK.model_dump()
    for q in data["questions"]:
        if q["phase"] == "safety":
            q["fact"] = "duration"  # even a fact the complaint gives does not remove it
    rigged = QuestionBank.model_validate(data)
    complaint = "Back pain since 2 days after a fall, my left knee is hot, I fainted suddenly."
    assert not known_question_ids(rigged, complaint) & safety_question_ids(rigged)


def test_the_checklist_options_never_depend_on_the_complaint() -> None:
    """Safety rule 1: the danger-sign checklist is a fixed list, not filtered by facts."""
    assert len(DANGER_OPTIONS) == len(DANGER_QUESTION_IDS) + 2  # + "not sure", "none"
    offered = candidates(BANK, [], None, "chest", 30, "Chest pain, I fainted suddenly")
    assert all(q.red_flag_id is None and not q.is_safety for q in offered)
    assert safety_question_ids(BANK) >= DANGER_QUESTION_IDS


def test_candidates_offer_only_questions_for_the_leading_clinics() -> None:
    offered = candidates(BANK, [], {"ORTHO": 0.7, "NEURO_NEUROMUSCULAR": 0.2, "GM": 0.1}, "back")
    assert offered and all(
        {"ORTHO", "NEURO_NEUROMUSCULAR", "GM"} & set(q.separates) for q in offered
    )
    assert not any(set(q.separates) <= {"CARDIO", "NEURO_HEADACHE"} for q in offered)


def test_a_tremor_complaint_in_the_head_area_gets_movement_questions_first() -> None:
    offered = candidates(BANK, [], None, "head", complaint="Tremor in my hands when I write.")
    assert any("NEURO_MOVEMENT" in q.separates for q in offered[:3])
    assert "hd_05" not in [q.id for q in offered[:3]]  # not "sick or vomit with the headache"


def test_asking_one_how_long_question_drops_the_others() -> None:
    """Groups overlap (back pain and injury both ask "how long"): one answer covers them all."""
    complaint = "My back hurts after lifting a box."
    first = [q.id for q in candidates(BANK, [], None, "back", 30, complaint)]
    assert "ob_01" in first and "oi_02" in first
    after = [q.id for q in candidates(BANK, ["ob_01"], None, "back", 30, complaint)]
    assert {"ob_01", "oi_02", "on_01"}.isdisjoint(after)


def test_the_ai_always_has_at_least_three_questions_to_choose_from() -> None:
    asked = [q.id for q in BANK.questions if "GM" in q.separates]
    assert len(candidates(BANK, asked, {"GM": 1.0}, "general")) >= 3
