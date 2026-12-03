"""Question bank: schema, per-target coverage, and the red-flag Yes/No rule (CLAUDE.md §7)."""

import pytest
from pydantic import ValidationError

from app.questions.bank import (
    MIN_QUESTIONS_PER_TARGET,
    Question,
    QuestionBank,
    bank_errors,
    load_bank,
)
from app.questions.golden import screen_fired
from app.safety.rules import load_rules

BANK = load_bank()
RULES = load_rules()
INDEX = {q.id: q for q in BANK.questions}
RED_FLAG_QUESTIONS = [q for q in BANK.questions if q.red_flag_id is not None]


def test_bank_passes_schema_rules_and_coverage() -> None:
    assert bank_errors(BANK, {r.id for r in RULES.rules}) == []


def test_eight_routing_targets() -> None:
    assert len(BANK.targets) == 8


@pytest.mark.parametrize("code", sorted(load_bank().targets))
def test_each_target_has_enough_questions(code: str) -> None:
    count = sum(1 for q in BANK.questions if code in q.separates)
    assert count >= MIN_QUESTIONS_PER_TARGET, code


def test_every_red_flag_rule_has_a_question() -> None:
    assert {q.red_flag_id for q in RED_FLAG_QUESTIONS} == {r.id for r in RULES.rules}


@pytest.mark.parametrize("question", RED_FLAG_QUESTIONS, ids=lambda q: q.id)
def test_yes_tap_triggers_the_rule(question: Question) -> None:
    assert screen_fired(INDEX, RULES, "", {question.id: "Yes"}) == {question.red_flag_id}


@pytest.mark.parametrize("question", RED_FLAG_QUESTIONS, ids=lambda q: q.id)
def test_no_tap_never_triggers_the_rule(question: Question) -> None:
    assert screen_fired(INDEX, RULES, "", {question.id: "No"}) == set()


def test_question_wording_is_never_scanned() -> None:
    # ca_09 reads "Does the chest pain spread to your arm...?" — the wording must not fire.
    assert screen_fired(INDEX, RULES, "", {"ca_09": "No"}) == set()
    assert "chest pain" in INDEX["ca_09"].text.lower()


@pytest.mark.parametrize(
    "question", [q for q in BANK.questions if q.red_flag_id is None], ids=lambda q: q.id
)
def test_non_red_flag_yes_tap_fires_nothing(question: Question) -> None:
    assert screen_fired(INDEX, RULES, "", {question.id: "Yes"}) == set()


def test_red_flag_question_needs_yes_and_no_options() -> None:
    with pytest.raises(ValidationError):
        Question(
            id="xx_01",
            text="Is it bad?",
            options=["Yes", "Maybe"],
            separates=["GM"],
            red_flag_id="RF-BLEED-01",
        )


def _bank(questions: list[dict[str, object]]) -> QuestionBank:
    return QuestionBank.model_validate(
        {"version": 1, "targets": {"GM": "General Medicine"}, "questions": questions}
    )


def test_question_text_must_be_a_question() -> None:
    with pytest.raises(ValidationError):
        Question(id="xx_01", text="Fever is present.", separates=["GM"])


def test_bank_rejects_unknown_target() -> None:
    with pytest.raises(ValidationError):
        _bank([{"id": "gm_01", "text": "Do you have a fever?", "separates": ["ZZZ"]}])


def test_bank_rejects_duplicate_ids() -> None:
    with pytest.raises(ValidationError):
        _bank(
            [
                {"id": "gm_01", "text": "Do you have a fever?", "separates": ["GM"]},
                {"id": "gm_01", "text": "Do you have a cough?", "separates": ["GM"]},
            ]
        )


# Wording rule (data/question_bank/questions.yaml): plain words a school student understands;
# any medical term is explained in brackets.
BANNED_TERMS = ("palpitation", "emg", "tia", "exert", "procedure", "episode", "syncope", "angina")
MUST_EXPLAIN = {
    "seizure": "fit (seizure)",
    "constipation": "constipation (",
    "mini stroke": "mini stroke (",
}


@pytest.mark.parametrize("question", BANK.questions, ids=lambda q: q.id)
def test_question_uses_plain_words(question: Question) -> None:
    words = question.text.lower().replace("?", " ").replace(",", " ").split()
    for term in BANNED_TERMS:
        assert not any(w.startswith(term) for w in words), (question.id, term)
    text = question.text.lower()
    for term, explained in MUST_EXPLAIN.items():
        if term in text:
            assert explained in text, (question.id, term)


@pytest.mark.parametrize("code", sorted(load_bank().targets))
def test_department_names_explain_medical_words(code: str) -> None:
    name = BANK.targets[code]
    for term in ("Orthopaedics", "Cardiology", "Neurology"):
        if term in name:
            assert f"{term} (" in name, (code, name)
