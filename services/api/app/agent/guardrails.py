"""Output guardrails: every LLM reply is checked before it is used.

A reply is rejected (and the gateway moves on: retry, Claude, then the fixed questionnaire) when:
- it is not a single JSON object of the fixed schema (extra or missing fields included);
- next_step names a question that is not in the bank, was already asked, or is the free-form
  question when that has been used; or names an unknown routing target;
- the probabilities do not add up to about 1;
- it contains diagnosis-like text (CLAUDE.md §2, rule 1).

Condition names (for example "migraine") are allowed only when the patient used the word, so a
summary can repeat the patient but never add a condition of its own.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Final

from pydantic import ValidationError

from app.agent.schemas import FREE_TEXT_ID, NextStepReply, SummaryReply

PROBABILITY_TOLERANCE: Final[float] = 0.02

# Always refused, whatever the patient wrote: clinical judgement or advice.
_JUDGEMENT: Final[tuple[str, ...]] = (
    r"diagnos\w*",
    r"assessment",
    r"likely[ _]condition",
    r"likely cause",
    r"differential",
    r"suffering from",
    r"sounds like",
    r"consistent with",
    r"suggestive of",
    r"indicative of",
    r"urgen(?:t|cy)",
    r"triage",
    r"prognosis",
    r"treatment",
    r"prescri\w*",
    r"medication",
    r"dosage",
    r"you should take",
)
# Refused unless the patient used the same words.
_CONDITIONS: Final[tuple[str, ...]] = (
    "heart attack",
    "angina",
    "stroke",
    "migraine",
    "epilepsy",
    "parkinson",
    "meningitis",
    "arthritis",
    "fracture",
    "sciatica",
    "slipped disc",
    "diabetes",
    "hypertension",
    "infection",
    "tumour",
    "tumor",
    "cancer",
    "dementia",
    "neuropathy",
    "gout",
    "asthma",
    "pneumonia",
    "dengue",
    "malaria",
    "typhoid",
    "sprain",
    "vertigo",
    "myasthenia",
)
_JUDGEMENT_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:" + "|".join(_JUDGEMENT) + r")\b", re.IGNORECASE
)


class GuardrailError(ValueError):
    """The reply cannot be used."""


def diagnosis_like(text: str, patient_text: str = "") -> str | None:
    """Return the offending phrase if the text reads as clinical judgement, else None."""
    found = _JUDGEMENT_RE.search(text)
    if found:
        return found.group(0)
    lowered, patient = text.lower(), patient_text.lower()
    for term in _CONDITIONS:
        pattern = rf"\b{re.escape(term)}"
        if re.search(pattern, lowered) and not re.search(pattern, patient):
            return term
    return None


def parse_json_object(raw: str) -> dict[str, object]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise GuardrailError(f"not JSON: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise GuardrailError("not a JSON object")
    return value


@dataclass(frozen=True)
class NextStepContext:
    bank_ids: frozenset[str]
    asked: frozenset[str]
    free_text_available: bool


def validate_next_step(raw: str, ctx: NextStepContext) -> NextStepReply:
    phrase = diagnosis_like(raw)
    if phrase:
        raise GuardrailError(f"diagnosis-like text: {phrase!r}")
    try:
        reply = NextStepReply.model_validate(parse_json_object(raw))
    except ValidationError as exc:
        raise GuardrailError(f"wrong format: {exc.error_count()} error(s)") from exc
    total = sum(reply.target_probs.as_dict().values())
    if abs(total - 1.0) > PROBABILITY_TOLERANCE:
        raise GuardrailError(f"probabilities add up to {total:.3f}, not 1")
    if reply.stop:
        return reply
    qid = reply.question_id
    if qid == FREE_TEXT_ID:
        if not ctx.free_text_available:
            raise GuardrailError("free-form question already used")
    elif qid not in ctx.bank_ids:
        raise GuardrailError(f"question {qid!r} is not in the bank")
    elif qid in ctx.asked:
        raise GuardrailError(f"question {qid!r} was already asked")
    return reply


def validate_summary(raw: str, patient_text: str) -> SummaryReply:
    try:
        reply = SummaryReply.model_validate(parse_json_object(raw))
    except ValidationError as exc:
        raise GuardrailError(f"wrong format: {exc.error_count()} error(s)") from exc
    for text in (reply.patient_summary, reply.doctor_card.chief_complaint):
        phrase = diagnosis_like(text, patient_text)
        if phrase:
            raise GuardrailError(f"diagnosis-like text: {phrase!r}")
    return reply
