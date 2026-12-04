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
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import ValidationError

from app.agent.schemas import FREE_TEXT_ID, ChiefComplaintReply, NextStepReply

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


# ---- the patient's own words ----------------------------------------------------------------

_DIGIT_WORDS: Final[dict[str, str]] = {
    w: str(i)
    for i, w in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        ]  # noqa: SIM905
    )
} | {"thirty": "30", "forty": "40", "fifty": "50", "hundred": "100"}
_A_UNIT: Final[re.Pattern[str]] = re.compile(
    r"\b(?:a|an|one)\s+(?=(?:minute|hour|day|week|fortnight|month|year)s?\b)"
)
# Joining words a chief complaint may use even if the patient did not.
_FUNCTION_WORDS: Final[frozenset[str]] = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "from",
        "with",
        "without",
        "since",
        "by",
        "my",
        "his",
        "her",
        "their",
        "its",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "has",
        "have",
        "had",
        "do",
        "does",
        "did",
        "not",
        "no",
        "very",
        "some",
        "any",
        "this",
        "that",
        "these",
        "those",
        "when",
        "while",
        "after",
        "before",
        "during",
        "about",
        "since",
        "than",
        "then",
        "also",
        "both",
    ]  # noqa: SIM905
)


def normalise_numbers(text: str) -> str:
    """Lower-case, number words to digits, and "a week" / "an hour" to "1 week" / "1 hour", so
    "three days" and "3 days" compare equal."""
    lowered = _A_UNIT.sub("1 ", text.lower())
    return re.sub(r"[a-z]+", lambda m: _DIGIT_WORDS.get(m.group(0), m.group(0)), lowered)


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s", "ly"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


# Words about how long or when (T12): the chief complaint never carries them, because the doctor
# card's duration field is filled by code from the patient's own words.
_TIME_WORDS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:since|ago|for\s+(?:a|an|one|two|three|four|five|six|seven|\d+|few|several|some|many"
    r"|the\s+(?:last|past))\b|(?:last|past|this|next)\s+(?:few\s+)?\w*\s*"
    r"(?:days?|weeks?|months?|years?|night|morning|evening)|yesterday|today|tonight|tomorrow"
    r"|days?|weeks?|months?|years?|yrs?|hours?|hrs?|minutes?|mins?|fortnight|morning|evening"
    r"|night|recently|lately|onwards?|daily|\d{1,2}(?::\d{2})?\s*(?:am|pm))\b",
    re.IGNORECASE,
)


def mentions_time(text: str) -> str | None:
    """The first duration or time word in `text` (a chief complaint), or None."""
    found = _TIME_WORDS.search(text)
    return found.group(0) if found else None


def words_not_from_patient(text: str, sources: Sequence[str]) -> list[str]:
    """Words in `text` (a chief complaint) that the patient did not use: not in the complaint,
    a free-text answer, or a question they answered Yes to. Plural/tense endings, number words
    and joining words are allowed."""
    allowed = {_stem(w) for s in sources for w in re.findall(r"[a-z0-9]+", normalise_numbers(s))}
    words = re.findall(r"[a-z0-9]+", normalise_numbers(text))
    return [w for w in words if w not in _FUNCTION_WORDS and _stem(w) not in allowed]


@dataclass(frozen=True)
class NextStepContext:
    bank_ids: frozenset[str]
    asked: frozenset[str]
    free_text_available: bool
    patient_text: str = ""  # condition words in the chief complaint are allowed if found here


def validate_next_step(raw: str, ctx: NextStepContext) -> NextStepReply:
    data = parse_json_object(raw)
    chief = data.get("chief_complaint")
    # The chief complaint may repeat the patient's own condition words ("my migraine"); the
    # rest of the reply may not name a condition at all.
    rest = raw.replace(chief, "") if isinstance(chief, str) and chief else raw
    phrase = diagnosis_like(rest) or (
        diagnosis_like(chief, ctx.patient_text) if isinstance(chief, str) else None
    )
    if phrase:
        raise GuardrailError(f"diagnosis-like text: {phrase!r}")
    try:
        reply = NextStepReply.model_validate(data)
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


def validate_chief_complaint(
    raw: str, patient_text: str, sources: Sequence[str] | None = None
) -> ChiefComplaintReply:
    """The summary step's reply: only the chief complaint, with no diagnosis-like wording and,
    when `sources` are given, only the patient's own words."""
    try:
        reply = ChiefComplaintReply.model_validate(parse_json_object(raw))
    except ValidationError as exc:
        raise GuardrailError(f"wrong format: {exc.error_count()} error(s)") from exc
    phrase = diagnosis_like(reply.chief_complaint, patient_text)
    if phrase:
        raise GuardrailError(f"diagnosis-like text: {phrase!r}")
    if sources is not None:
        extra = words_not_from_patient(reply.chief_complaint, sources)
        if extra:
            raise GuardrailError(f"words the patient did not use: {extra}")
    return reply
