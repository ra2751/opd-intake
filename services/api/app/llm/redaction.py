"""PII redaction before any text reaches an LLM or a trace (CLAUDE.md §2, rule 4).

Presidio pattern recognisers only (no spaCy model):
- generic patterns: Indian mobile numbers, email addresses, 12-digit ID numbers (Aadhaar-like);
- the session's known PII as deny-lists: the patient's registered name (full and each part) and
  locality, and their phone number.

Limit: a pattern recogniser cannot find names it was not told about (a relative's name typed into
the complaint, for example). The gateway contract keeps names out structurally: only age, sex and
symptom text are passed in, and this redaction is the second line of defence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

from presidio_analyzer import Pattern, PatternRecognizer

PLACEHOLDERS: Final[dict[str, str]] = {
    "PERSON": "[NAME]",
    "PHONE_NUMBER": "[PHONE]",
    "EMAIL_ADDRESS": "[EMAIL]",
    "ID_NUMBER": "[ID]",
    "LOCATION": "[PLACE]",
}

_GENERIC = (
    PatternRecognizer(
        supported_entity="PHONE_NUMBER",
        patterns=[
            Pattern(
                "in_mobile",
                r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)",
                0.8,
            )
        ],
    ),
    PatternRecognizer(
        supported_entity="EMAIL_ADDRESS",
        patterns=[Pattern("email", r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", 0.9)],
    ),
    PatternRecognizer(
        supported_entity="ID_NUMBER",
        patterns=[Pattern("aadhaar_like", r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)", 0.6)],
    ),
)

_MIN_NAME_PART = 3


@dataclass(frozen=True)
class KnownPII:
    """PII the system already holds for this patient, used as exact deny-lists."""

    name: str | None = None
    phone: str | None = None
    locality: str | None = None


@dataclass(frozen=True)
class RedactionResult:
    text: str
    entities: tuple[str, ...] = field(default_factory=tuple)


def _name_terms(name: str) -> list[str]:
    parts = [p for p in re.split(r"\s+", name.strip()) if len(p) >= _MIN_NAME_PART]
    return sorted({name.strip(), *parts}, key=len, reverse=True)


def _phone_pattern(phone: str) -> str | None:
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 10:
        return None
    local = digits[-10:]
    # The 10 local digits with optional separators, with or without a +91 / 0 prefix.
    body = r"[\s-]?".join(re.escape(d) for d in local)
    return rf"(?<!\d)(?:\+?91[\s-]?|0)?{body}(?!\d)"


def _recognisers(pii: KnownPII) -> list[PatternRecognizer]:
    found: list[PatternRecognizer] = list(_GENERIC)
    if pii.name and pii.name.strip():
        found.append(PatternRecognizer(supported_entity="PERSON", deny_list=_name_terms(pii.name)))
    if pii.locality and pii.locality.strip():
        found.append(
            PatternRecognizer(supported_entity="LOCATION", deny_list=[pii.locality.strip()])
        )
    if pii.phone:
        pattern = _phone_pattern(pii.phone)
        if pattern:
            found.append(
                PatternRecognizer(
                    supported_entity="PHONE_NUMBER",
                    patterns=[Pattern("known_phone", pattern, 1.0)],
                )
            )
    return found


def redact(text: str, pii: KnownPII | None = None) -> RedactionResult:
    """Replace PII spans with placeholders such as [NAME] and [PHONE]."""
    spans: list[tuple[int, int, str]] = []
    for recogniser in _recognisers(pii or KnownPII()):
        entity = recogniser.supported_entities[0]
        for hit in recogniser.analyze(text, entities=[entity], nlp_artifacts=None):
            spans.append((hit.start, hit.end, entity))
    if not spans:
        return RedactionResult(text)
    # Longest span first at each start; drop spans that overlap one already kept.
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    kept: list[tuple[int, int, str]] = []
    for start, end, entity in spans:
        if kept and start < kept[-1][1]:
            if end > kept[-1][1]:
                prev_start, _, prev_entity = kept[-1]
                kept[-1] = (prev_start, end, prev_entity)
            continue
        kept.append((start, end, entity))
    out: list[str] = []
    cursor = 0
    for start, end, entity in kept:
        out.append(text[cursor:start])
        out.append(PLACEHOLDERS[entity])
        cursor = end
    out.append(text[cursor:])
    return RedactionResult("".join(out), tuple(sorted({e for _, _, e in kept})))
