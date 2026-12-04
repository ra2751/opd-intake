"""Red-flag rules engine. Deterministic code, run on every answer before any LLM call.

Matching: text is lowercased, apostrophes are dropped, and words are split on non-letters.
A text word matches a rule word if they are equal, or if the rule word has 4+ letters and is within
a typo budget: 1 edit for words of 4-7 letters, 2 edits for 8+. An adjacent swap (for example
'chset' for 'chest') counts as one edit. Words under 4 letters match exactly. Words in the
red_flags.yaml common_words list are never corrected.
A rule fires when every group has at least one phrase that appears as consecutive words.

Level: "emergency" (default) stops the kiosk and alerts staff. "urgent" (rules version 4: hot
joint, calf clot) gives staff a priority tag only; the patient carries on and is booked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

import yaml

RULES_PATH: Final[Path] = Path(__file__).with_name("red_flags.yaml")
LEVELS: Final[frozenset[str]] = frozenset({"emergency", "urgent"})
# Not a text rule: the patient was not sure about a danger sign (checklist or a danger-sign
# question). Urgent: a staff priority tag, never treated as "No", no emergency screen.
UNSURE_SIGN_ID: Final[str] = "UNSURE-DANGER-SIGN"
_APOSTROPHES = re.compile(r"['’`]")
_NON_LETTERS = re.compile(r"[^a-z]+")


def _words(text: str) -> list[str]:
    return [w for w in _NON_LETTERS.sub(" ", _APOSTROPHES.sub("", text.lower())).split() if w]


def _max_edits(word: str) -> int:
    """Typo budget for a text word: none under 4 letters, one edit up to 7 letters, two from 8.

    One edit only for 4-7 letters keeps everyday words from landing on rule words (for example
    'finding' for 'fainting', which is two edits).
    """
    if len(word) < 4:
        return 0
    return 1 if len(word) <= 7 else 2


def _edit_distance(a: str, b: str) -> int:
    """Optimal string alignment distance: insert, delete, substitute, or swap adjacent letters."""
    rows = len(a) + 1
    cols = len(b) + 1
    d = [[0] * cols for _ in range(rows)]
    for i in range(rows):
        d[i][0] = i
    for j in range(cols):
        d[0][j] = j
    for i in range(1, rows):
        for j in range(1, cols):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


@dataclass(frozen=True)
class Rule:
    id: str
    family: str
    description: str
    groups: tuple[tuple[tuple[str, ...], ...], ...]  # group -> phrase -> words
    level: str = "emergency"


@dataclass(frozen=True)
class Hit:
    rule_id: str
    matched: tuple[str, ...]  # one matched phrase per group


@dataclass(frozen=True)
class RedFlagResult:
    triggered: bool
    hits: tuple[Hit, ...]
    rules_version: int


class RedFlagRules:
    def __init__(self, data: dict[str, Any]) -> None:
        self.version: int = int(data["version"])
        self.header: str = str(data["header"])
        self.rules: tuple[Rule, ...] = tuple(self._parse(r) for r in data["rules"])
        ids = [r.id for r in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate rule id in red_flags.yaml")
        self._vocabulary: tuple[str, ...] = tuple(
            sorted({w for r in self.rules for g in r.groups for p in g for w in p})
        )
        self._vocab_set = frozenset(self._vocabulary)
        self._common: frozenset[str] = frozenset(data.get("common_words", []))
        self._accept_cache: dict[str, frozenset[str]] = {}

    @staticmethod
    def _parse(raw: dict[str, Any]) -> Rule:
        groups: list[tuple[tuple[str, ...], ...]] = []
        for group in raw["all_of"]:
            if not group:
                raise ValueError(f"{raw['id']}: empty group")
            groups.append(tuple(tuple(_words(p)) for p in group))
        if not groups:
            raise ValueError(f"{raw['id']}: no groups")
        level = str(raw.get("level", "emergency"))
        if level not in LEVELS:
            raise ValueError(f"{raw['id']}: unknown level {level}")
        return Rule(raw["id"], raw["family"], raw["description"], tuple(groups), level)

    def level(self, rule_id: str) -> str:
        if rule_id == UNSURE_SIGN_ID:
            return "urgent"
        return next(r.level for r in self.rules if r.id == rule_id)

    def is_urgent(self, rule_id: str) -> bool:
        return self.level(rule_id) == "urgent"

    def _accepted_rule_words(self, word: str) -> frozenset[str]:
        """Rule words that this text word may stand for."""
        cached = self._accept_cache.get(word)
        if cached is not None:
            return cached
        if word in self._vocab_set:
            accepted = frozenset({word})
        elif word in self._common:
            accepted = frozenset()  # common English word; never corrected to a rule word
        else:
            limit = _max_edits(word)
            accepted = frozenset(
                v
                for v in self._vocabulary
                if limit
                and len(v) >= 4
                and abs(len(v) - len(word)) <= limit
                and _edit_distance(word, v) <= limit
            )
        self._accept_cache[word] = accepted
        return accepted

    def check(self, text: str) -> RedFlagResult:
        words = _words(text)
        # positions[v] = indexes of text words that may stand for rule word v
        positions: dict[str, set[int]] = {}
        for i, w in enumerate(words):
            for v in self._accepted_rule_words(w):
                positions.setdefault(v, set()).add(i)
        hits: list[Hit] = []
        for rule in self.rules:
            matched: list[str] = []
            for group in rule.groups:
                found = next((p for p in group if _phrase_at(p, positions)), None)
                if found is None:
                    break
                matched.append(" ".join(found))
            else:
                hits.append(Hit(rule.id, tuple(matched)))
        return RedFlagResult(bool(hits), tuple(hits), self.version)


def _phrase_at(phrase: tuple[str, ...], positions: dict[str, set[int]]) -> bool:
    """True if the phrase's words occur at consecutive text positions."""
    if not phrase or any(w not in positions for w in phrase):
        return False
    starts = positions[phrase[0]]
    return any(all(start + k in positions[w] for k, w in enumerate(phrase)) for start in starts)


@lru_cache(maxsize=1)
def load_rules(path: Path = RULES_PATH) -> RedFlagRules:
    """Load and validate red_flags.yaml with yaml.safe_load. Cached for the process."""
    return RedFlagRules(yaml.safe_load(path.read_text(encoding="utf-8")))
