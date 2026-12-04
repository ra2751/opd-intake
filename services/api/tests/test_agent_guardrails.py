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
    mentions_time,
    validate_chief_complaint,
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


# ---- chief complaint in the stopping reply (T9: saves the summary call) --------------------------


def test_a_stopping_reply_carries_the_chief_complaint() -> None:
    raw = _next(question_id="", stop=True, chief_complaint="Knee hurts on stairs")
    assert validate_next_step(raw, CTX).chief_complaint == "Knee hurts on stairs"
    assert validate_next_step(_next(), CTX).chief_complaint == ""  # older replies still parse


def test_the_chief_complaint_may_repeat_only_the_patients_own_condition_words() -> None:
    ctx = NextStepContext(CTX.bank_ids, CTX.asked, True, patient_text="my migraine is back")
    ok = _next(question_id="", stop=True, chief_complaint="Migraine is back")
    assert validate_next_step(ok, ctx).chief_complaint == "Migraine is back"
    with pytest.raises(GuardrailError, match="diagnosis-like"):
        validate_next_step(_next(question_id="", stop=True, chief_complaint="Migraine"), CTX)
    with pytest.raises(GuardrailError, match="diagnosis-like"):  # judgement words: never
        validate_next_step(
            _next(question_id="", stop=True, chief_complaint="Diagnosis: migraine"), ctx
        )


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


# ---- chief complaint (the only AI-written part of the summary step) -----------------------------


def _chief(chief: str) -> str:
    return json.dumps({"chief_complaint": chief})


def test_a_plain_chief_complaint_passes() -> None:
    reply = validate_chief_complaint(_chief("Knee hurts on the stairs"), "knee hurts")
    assert reply.chief_complaint == "Knee hurts on the stairs"


@pytest.mark.parametrize(
    "chief",
    [
        "Knee pain, likely arthritis",
        "Chest pain that sounds like angina",
        "Diagnosis: a sprain",
        "Urgent knee pain, needs painkillers as treatment",
        "May need a prescription",
    ],
)
def test_chief_complaints_with_clinical_judgement_are_rejected(chief: str) -> None:
    with pytest.raises(GuardrailError, match="diagnosis-like"):
        validate_chief_complaint(_chief(chief), "my knee hurts and my chest hurts")


def test_a_condition_word_is_allowed_only_if_the_patient_used_it() -> None:
    patient = "I have migraine again, the same as before"
    assert validate_chief_complaint(_chief("Migraine is back"), patient)
    with pytest.raises(GuardrailError):
        validate_chief_complaint(_chief("Migraine"), "headache")


@pytest.mark.parametrize(
    "raw",
    [
        json.dumps({"chief_complaint": "Knee pain", "assessment": "OA"}),
        json.dumps({"patient_summary": "You told us your knee hurts.", "chief_complaint": "Knee"}),
        json.dumps({"chief_complaint": ""}),
    ],
)
def test_the_reply_cannot_add_fields_or_be_empty(raw: str) -> None:
    with pytest.raises(GuardrailError):
        validate_chief_complaint(raw, "knee")


def test_the_summary_call_must_use_the_patients_words_when_sources_are_given() -> None:
    sources = ["My knee hurts when I climb stairs"]
    assert validate_chief_complaint(_chief("Knee hurts on stairs"), "", sources)
    with pytest.raises(GuardrailError, match="did not use"):
        validate_chief_complaint(_chief("Right knee pain"), "", sources)


def test_diagnosis_detector_ignores_ordinary_words() -> None:
    assert diagnosis_like("You told us the pain started on Monday and is worse at night.") is None
    assert diagnosis_like('{"NEURO_STROKE": 0.1}') is None


# ---- no duration or time in the chief complaint (T12) ------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Left calf swollen and painful for two days.",
        "Fever since yesterday",
        "Headache for 3 weeks",
        "Back pain for the last month",
        "Chest pain this morning",
        "Dizzy 2 hours ago",
        "Knee pain worse at night",
        "Cough for a few days",
        "Fits started at 10 am",
    ],
)
def test_a_time_word_is_found(text: str) -> None:
    assert mentions_time(text) is not None


@pytest.mark.parametrize(
    "text",
    ["Left calf swollen and painful", "Knee hurts on stairs", "Shaking in both hands", ""],
)
def test_no_time_word(text: str) -> None:
    assert mentions_time(text) is None
