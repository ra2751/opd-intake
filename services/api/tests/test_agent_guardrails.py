"""Input and output guardrails for the intake agent (no database, no LLM)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from app.agent.guardrails import (
    GuardrailError,
    NextStepContext,
    diagnosis_like,
    validate_next_step,
    words_not_from_patient,
)
from app.agent.schemas import TARGETS, ComplaintRequest, PatientText, clean_text

CTX = NextStepContext(
    bank_ids=frozenset({"or_01", "or_02", "ca_09"}),
    asked=frozenset({"or_02"}),
    free_text_available=True,
)


def _probs(**weights: float) -> dict[str, float]:
    rest = [t for t in TARGETS if t not in weights]
    left = 1.0 - sum(weights.values())
    return {t: weights.get(t, left / len(rest)) for t in TARGETS}


def _next(**overrides: Any) -> str:
    reply: dict[str, Any] = {
        "question_id": "or_01",
        "target_probs": _probs(ORTHO=0.6),
        "stop": False,
    }
    reply.update(overrides)
    return json.dumps(reply)


# ---- input -------------------------------------------------------------------------------------


def test_control_and_format_characters_are_removed() -> None:
    assert clean_text("Knee\x00 pain‮\r\n since\tMonday​ ") == "Knee pain since Monday"


def test_patient_text_is_limited_to_500_characters_after_cleaning() -> None:
    adapter: TypeAdapter[str] = TypeAdapter(PatientText)
    assert adapter.validate_python("a" * 500 + "\x00\x00") == "a" * 500
    with pytest.raises(ValidationError):
        adapter.validate_python("a" * 501)
    with pytest.raises(ValidationError):
        adapter.validate_python(" \x00 ")


def test_complaint_body_area_is_a_fixed_list() -> None:
    with pytest.raises(ValidationError):
        ComplaintRequest.model_validate({"body_area": "soul", "text": "pain"})


# ---- next_step ---------------------------------------------------------------------------------


def test_a_valid_next_step_passes() -> None:
    reply = validate_next_step(_next(), CTX)
    assert reply.question_id == "or_01" and not reply.stop


def test_json_in_a_code_fence_is_accepted() -> None:
    assert validate_next_step(f"```json\n{_next()}\n```", CTX).question_id == "or_01"


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("", "not JSON"),
        ("Sure! Here is the JSON", "not JSON"),
        ("[1, 2]", "not a JSON object"),
        (_next(question_id="xx_99"), "not in the bank"),
        (_next(question_id="or_02"), "already asked"),
        (_next(target_probs={**_probs(), "DERMA": 0.0}), "wrong format"),
        (_next(target_probs={k: v for k, v in _probs().items() if k != "GM"}), "wrong format"),
        (_next(target_probs=_probs(ORTHO=0.9) | {"GM": 0.5}), "add up to"),
        (_next(target_probs=_probs() | {"ORTHO": -0.1}), "wrong format"),
        (_next(diagnosis="arthritis"), "diagnosis-like"),
        (_next(likely_condition="sprain"), "diagnosis-like"),
        (_next(urgency="high"), "diagnosis-like"),
        (_next(stop="yes please"), "wrong format"),
    ],
    ids=[
        "empty",
        "prose",
        "array",
        "unknown-question",
        "repeat-question",
        "unknown-target",
        "missing-target",
        "probs-not-1",
        "negative-prob",
        "diagnosis-field",
        "likely-condition-field",
        "urgency-field",
        "bad-stop",
    ],
)
def test_bad_next_step_replies_are_rejected(raw: str, reason: str) -> None:
    with pytest.raises(GuardrailError, match=reason):
        validate_next_step(raw, CTX)


def test_free_text_question_only_once() -> None:
    assert validate_next_step(_next(question_id="free_text"), CTX).question_id == "free_text"
    used = NextStepContext(CTX.bank_ids, CTX.asked, free_text_available=False)
    with pytest.raises(GuardrailError, match="already used"):
        validate_next_step(_next(question_id="free_text"), used)


def test_stop_needs_no_question() -> None:
    reply = validate_next_step(
        _next(question_id="", stop=True, target_probs=_probs(ORTHO=0.9)), CTX
    )
    assert reply.stop


# ---- the AI writes no doctor-card text (T12: the chief complaint is the complaint text) ----------


def test_a_reply_with_a_chief_complaint_field_is_rejected() -> None:
    raw = _next(question_id="", stop=True, chief_complaint="Knee hurts on stairs")
    with pytest.raises(GuardrailError, match="wrong format"):
        validate_next_step(raw, CTX)


def test_a_reply_with_clinical_judgement_is_rejected() -> None:
    with pytest.raises(GuardrailError, match="diagnosis-like"):
        validate_next_step(_next(question_id="", stop=True, note="likely arthritis"), CTX)


# The eval's code check still compares the card's chief complaint with the patient's words.
@pytest.mark.parametrize(
    ("chief", "extra"),
    [
        ("Fever and body pain since two days", []),
        ("Fever, body pain for 2 days", []),
        ("Hard to put weight on leg", []),  # from a question answered Yes
        ("Knee pain", ["knee"]),
        ("Fever for three weeks", ["3", "weeks"]),
        ("Left leg weak", ["left", "weak"]),
    ],
)
def test_chief_complaint_words_must_come_from_the_patient(chief: str, extra: list[str]) -> None:
    sources = [
        "I have had fever and body pain since two days.",
        "Is it hard to put weight on your leg or to use your arm?",
    ]
    assert words_not_from_patient(chief, sources) == extra


def test_diagnosis_detector_ignores_ordinary_words() -> None:
    assert diagnosis_like("You told us the pain started on Monday and is worse at night.") is None
    assert diagnosis_like('{"NEURO_STROKE": 0.1}') is None
