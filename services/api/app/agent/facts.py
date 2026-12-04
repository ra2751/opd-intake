"""Facts the complaint already gives, so the kiosk does not ask about them again (T9).

Code reads four facts from the complaint: body side, duration, body part and sudden onset. It
also checks each bank question's `answered_by` pattern. A question whose answer is already in
the complaint is not offered to the AI, and the facts are listed for the AI.

Two safety rules:
- It errs on asking. A fact counts as known only when the complaint states it plainly: a
  negation just before it ("not sudden") or a hedge in the same part of the sentence ("maybe
  since yesterday", "not sure which side") means not known, so the question stays.
- Red-flag questions are never removed: the danger-sign checklist always asks them.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from app.questions.bank import QuestionBank

_FLAGS: Final[int] = re.IGNORECASE

# fact kind -> pattern. Bank questions carrying `fact: <kind>` are answered by it.
FACT_PATTERNS: Final[dict[str, re.Pattern[str]]] = {
    "side": re.compile(
        r"\b(?:left|right)\b|\bboth (?:sides|arms|legs|hands|feet)\b|\bone side\b", _FLAGS
    ),
    "duration": re.compile(
        r"\b(?:since|for) (?:the )?(?:last |past )?(?:a|an|one|two|three|four|five|six|seven|"
        r"eight|nine|ten|few|several|many|\d+) (?:minutes?|hours?|days?|weeks?|months?|years?)"
        r"\b|\bsince (?:yesterday|this morning|morning|last night|last week|last month|"
        r"last year|childhood|\w+day)\b|\b(?:started|began) (?:yesterday|this morning|today|"
        r"last night|last week)\b|\bfor (?:hours|days|weeks|months|years|a long time)\b"
        # T12: when the problem started, in the patient's words ("last year", "2 weeks ago")
        r"|\b(?:since )?(?:the )?(?:last|past|previous) (?:night|week|month|year|winter|summer"
        r"|few (?:days|weeks|months|years))\b"
        r"|\b(?:a|an|one|two|three|four|five|six|seven|eight|nine|ten|few|several|many|\d+) "
        r"(?:minutes?|hours?|days?|weeks?|months?|years?) ago\b"
        r"|\bsince (?:my )?(?:childhood|birth|school|i was (?:a )?(?:child|kid|baby|young))\b"
        r"|\bsince (?:many|several) (?:days|weeks|months|years)\b",
        _FLAGS,
    ),
    "body part": re.compile(
        r"\b(?:knees?|hips?|shoulders?|foot|feet|ankles?)\b",  # the joints oj_01 asks about
        _FLAGS,
    ),
    # Only an explicit word: "started this morning" does not say whether it came on suddenly.
    "onset": re.compile(r"\bsudden(?:ly)?\b|\ball of a sudden\b|\bout of nowhere\b", _FLAGS),
}

_HEDGE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:maybe|perhaps|possibly|probably|might|not sure|unsure|i think|i guess|"
    r"(?:do not|don'?t) know|or so)\b",
    _FLAGS,
)
# A negation within three words before the match: "not sudden", "no pain in my knee".
_NEGATION_BEFORE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:not|no|never|without|isn'?t|wasn'?t|didn'?t)\s+(?:\w+\s+){0,2}$", _FLAGS
)
_CLAUSE_BREAK: Final[re.Pattern[str]] = re.compile(r"[.,;!?]|\bbut\b", _FLAGS)


_SENTENCE_BREAK: Final[re.Pattern[str]] = re.compile(r"[.;!?]")
# Two sides offered as a choice ("left or right") is not knowing the side.
_EITHER: Final[re.Pattern[str]] = re.compile(r"\b(?:left or right|right or left)\b", _FLAGS)


def _span(text: str, start: int, end: int, breaks: re.Pattern[str]) -> tuple[int, int]:
    before = [m.end() for m in breaks.finditer(text, 0, start)]
    after = breaks.search(text, end)
    return (before[-1] if before else 0), (after.start() if after else len(text))


def certain(text: str, match: re.Match[str]) -> bool:
    """True only if the match is stated plainly: no negation just before it (same part of the
    sentence) and no hedge anywhere in the same sentence ("Numb leg, not sure which side")."""
    left, _ = _span(text, match.start(), match.end(), _CLAUSE_BREAK)
    s_left, s_right = _span(text, match.start(), match.end(), _SENTENCE_BREAK)
    sentence = text[s_left:s_right]
    return not (
        _NEGATION_BEFORE.search(text[left : match.start()])
        or _HEDGE.search(sentence)
        or _EITHER.search(sentence)
    )


def _certain_matches(pattern: re.Pattern[str], text: str) -> Iterator[re.Match[str]]:
    return (m for m in pattern.finditer(text) if certain(text, m))


@dataclass(frozen=True)
class Fact:
    kind: str
    phrase: str  # the patient's own words


def extract_facts(complaint: str) -> list[Fact]:
    """The facts the complaint states plainly, in the patient's own words."""
    facts = []
    for kind, pattern in FACT_PATTERNS.items():
        found = next(_certain_matches(pattern, complaint), None)
        if found:
            facts.append(Fact(kind, found.group(0)))
    return facts


def duration_phrase(complaint: str) -> str | None:
    found = next(_certain_matches(FACT_PATTERNS["duration"], complaint), None)
    return found.group(0) if found else None


def answered_question_ids(bank: QuestionBank, complaint: str) -> frozenset[str]:
    """Bank questions whose `answered_by` pattern the complaint matches plainly (symptoms the
    patient already described). Never a red-flag question."""
    return frozenset(
        q.id
        for q in bank.questions
        if q.answered_by
        and q.red_flag_id is None
        and not q.is_safety
        and any(_certain_matches(re.compile(q.answered_by, _FLAGS), complaint))
    )


def known_question_ids(bank: QuestionBank, complaint: str) -> frozenset[str]:
    """Bank questions the complaint already answers: the four facts plus `answered_by`
    patterns, each stated plainly. Never a red-flag question."""
    red_flag = {q.id for q in bank.questions if q.red_flag_id or q.is_safety}
    kinds = {f.kind for f in extract_facts(complaint)}
    facts = {q.id for q in bank.questions if q.fact in kinds}
    return frozenset((facts | answered_question_ids(bank, complaint)) - red_flag)


def facts_for_prompt(complaint: str) -> list[str]:
    """ "side: left"-style lines for the AI's "facts_known" list."""
    return [f"{f.kind}: {f.phrase}" for f in extract_facts(complaint)]
