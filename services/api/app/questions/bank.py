"""Question bank for the OPD intake (CLAUDE.md §7; file in data/question_bank/).

Questions are plain English, worded the way a receptionist would ask. A question may carry a
red_flag_id: a "Yes" tap on it triggers that rule; a "No" tap never does, and question wording is
never scanned for red flags.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final, Self

import yaml
from pydantic import BaseModel, Field, model_validator

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[4]
BANK_PATH: Final[Path] = REPO_ROOT / "data" / "question_bank" / "questions.yaml"
MIN_QUESTIONS_PER_TARGET: Final[int] = 10


class Question(BaseModel):
    id: str = Field(pattern=r"^[a-z]{2}_\d{2}$")
    text: str = Field(min_length=10, max_length=140)
    options: list[str] = Field(default_factory=lambda: ["Yes", "No"], min_length=2)
    separates: list[str] = Field(min_length=1)
    red_flag_id: str | None = None

    @model_validator(mode="after")
    def _check_question(self) -> Self:
        if not self.text.endswith("?"):
            raise ValueError(f"{self.id}: question text must end with '?'")
        if len(set(self.options)) != len(self.options):
            raise ValueError(f"{self.id}: duplicate options")
        if self.red_flag_id is not None and not {"Yes", "No"} <= set(self.options):
            raise ValueError(f"{self.id}: a red-flag question needs Yes and No options")
        return self


class QuestionBank(BaseModel):
    version: int = Field(ge=1)
    targets: dict[str, str]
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
        return self


def load_bank(path: Path = BANK_PATH) -> QuestionBank:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return QuestionBank.model_validate(raw)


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
