"""Question bank for the OPD intake (CLAUDE.md §7; file in data/question_bank/).

Questions are plain English, worded the way a receptionist would ask. A question may carry a
red_flag_id: a "Yes" tap on it triggers that rule; a "No" tap never does, and question wording is
never scanned for red flags.

v4 (T9) adds complaint groups (how a nurse thinks: back pain, headache, fits...), phases (1 easy
opening, 2 describe the problem, 3 deciding question, or "safety": a danger sign that is always on
the checklist), "needs" filters and urgent questions. v5 (T12) adds "body_part": a question about
one body part is offered only when the patient names it. NOT CLINICALLY VALIDATED.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final, Literal, Self

import yaml
from pydantic import BaseModel, Field, model_validator

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[4]
BANK_PATH: Final[Path] = REPO_ROOT / "data" / "question_bank" / "questions.yaml"
MIN_QUESTIONS_PER_TARGET: Final[int] = 10
GENERAL_GROUP: Final[str] = "general"  # the 11 general danger signs: on every checklist
FACT_KINDS: Final[frozenset[str]] = frozenset({"side", "duration", "body part", "onset"})
Phase = Literal[1, 2, 3, "safety"]
Status = Literal["draft", "approved", "retired"]
ACTIVE_STATUSES: Final[frozenset[str]] = frozenset({"draft", "approved"})
# Never force an answer: every question offers one of these.
NEUTRAL_OPTIONS: Final[frozenset[str]] = frozenset(
    {"Not sure", "Doesn't apply to me", "I have no shaking", "I have none",
     "I have no weakness", "Did not check"}
)  # fmt: skip


class Group(BaseModel):
    targets: list[str] = Field(min_length=1)
    match: str  # regex on the complaint (case-insensitive) that brings this group in
    areas: list[str] = Field(default_factory=list)  # body-area taps that bring this group in

    @model_validator(mode="after")
    def _check_group(self) -> Self:
        re.compile(self.match)
        return self


class Question(BaseModel):
    id: str = Field(pattern=r"^[a-z]{2}_\d{2}$")
    text: str = Field(min_length=10, max_length=140)
    options: list[str] = Field(default_factory=lambda: ["Yes", "No"], min_length=2)
    separates: list[str] = Field(min_length=1)
    red_flag_id: str | None = None
    # A case-insensitive regex on the complaint: a match means the complaint already answers
    # this question, so it is not offered to the AI.
    answered_by: str | None = None
    phase: Phase = 3
    groups: list[str] = Field(default_factory=list)
    needs: list[str] = Field(default_factory=list)  # offered only if patient words mention one
    # A case-insensitive regex: offered only if the patient's words name this body part (on top
    # of `needs`), so a shoulder question is never asked about an elbow (v5).
    body_part: str | None = None
    urgent: bool = False  # a Yes gives staff a priority tag (no emergency screen)
    fact: str | None = None  # the complaint fact that answers it (app/agent/facts.py)
    label: str | None = Field(default=None, max_length=120)  # checklist wording (safety only)
    covers: list[str] = Field(default_factory=list)  # specialist safety questions folded in here
    status: Status = "draft"  # the agent uses only draft and approved questions, never retired
    version: int = Field(default=1, ge=1)  # bumped when the wording changes

    @property
    def is_safety(self) -> bool:
        return self.phase == "safety"

    def answered_in(self, complaint: str) -> re.Match[str] | None:
        if self.answered_by is None:
            return None
        return re.search(self.answered_by, complaint, re.IGNORECASE)

    @model_validator(mode="after")
    def _check_question(self) -> Self:
        if self.answered_by is not None:
            try:
                re.compile(self.answered_by)
            except re.error as exc:
                raise ValueError(f"{self.id}: answered_by is not a valid regex: {exc}") from exc
        if not self.text.endswith("?"):
            raise ValueError(f"{self.id}: question text must end with '?'")
        if len(set(self.options)) != len(self.options):
            raise ValueError(f"{self.id}: duplicate options")
        if self.red_flag_id is not None and not {"Yes", "No"} <= set(self.options):
            raise ValueError(f"{self.id}: a red-flag question needs Yes and No options")
        if self.is_safety != (self.red_flag_id is not None):
            raise ValueError(f"{self.id}: safety questions, and only they, carry a red_flag_id")
        if self.body_part is not None:
            try:
                re.compile(self.body_part)
            except re.error as exc:
                raise ValueError(f"{self.id}: body_part is not a valid regex: {exc}") from exc
            if self.is_safety:
                raise ValueError(f"{self.id}: a safety question is asked of everyone it fits")
        if self.is_safety and self.answered_by is not None:
            raise ValueError(f"{self.id}: a safety question is never marked already answered")
        if self.fact is not None and self.fact not in FACT_KINDS:
            raise ValueError(f"{self.id}: unknown fact {self.fact}")
        return self


class QuestionBank(BaseModel):
    version: int = Field(ge=1)
    targets: dict[str, str]
    groups: dict[str, Group] = Field(default_factory=dict)
    questions: list[Question] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_bank(self) -> Self:
        ids = [q.id for q in self.questions]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate question ids: {duplicates}")
        unknown = sorted({t for q in self.questions for t in q.separates} - set(self.targets))
        if unknown:
            raise ValueError(f"unknown targets in separates: {unknown}")
        known_groups = set(self.groups) | {GENERAL_GROUP}
        bad = sorted({g for q in self.questions for g in q.groups} - known_groups)
        if bad:
            raise ValueError(f"unknown groups: {bad}")
        unknown = sorted({t for g in self.groups.values() for t in g.targets} - set(self.targets))
        if unknown:
            raise ValueError(f"unknown targets in groups: {unknown}")
        return self

    def in_group(self, group: str) -> list[Question]:
        return [q for q in self.questions if group in q.groups]


def load_bank(path: Path = BANK_PATH, *, include_retired: bool = False) -> QuestionBank:
    """The bank the agent uses: retired questions are left out (only draft and approved)."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    bank = QuestionBank.model_validate(raw)
    if include_retired:
        return bank
    return bank.model_copy(
        update={"questions": [q for q in bank.questions if q.status in ACTIVE_STATUSES]}
    )


def bank_errors(bank: QuestionBank, rule_ids: set[str]) -> list[str]:
    """Checks that need the rules engine, plus the per-target minimum."""
    errors: list[str] = []
    for question in bank.questions:
        if question.red_flag_id is not None and question.red_flag_id not in rule_ids:
            errors.append(f"{question.id}: unknown red_flag_id {question.red_flag_id}")
    for code in bank.targets:
        count = sum(1 for q in bank.questions if code in q.separates)
        if count < MIN_QUESTIONS_PER_TARGET:
            errors.append(f"{code}: {count} questions, need {MIN_QUESTIONS_PER_TARGET}")
    return errors
