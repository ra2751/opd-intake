"""Versioned prompt files (CLAUDE.md §2, rule 8): app/prompts/<name>.v<version>.md."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

PROMPTS_DIR: Final[Path] = Path(__file__).resolve().parents[1] / "prompts"
_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class Prompt:
    name: str
    version: int
    text: str

    @property
    def id(self) -> str:
        """The value logged with every LLM call, for example 'next_question.v1'."""
        return f"{self.name}.v{self.version}"


def load_prompt(name: str, version: int, directory: Path = PROMPTS_DIR) -> Prompt:
    if not _NAME.match(name) or version < 1:
        raise ValueError(f"invalid prompt reference {name!r} v{version}")
    path = directory / f"{name}.v{version}.md"
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"prompt file {path.name} is empty")
    return Prompt(name, version, text)
