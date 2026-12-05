"""T14: every file path in docs/governance_controls.md must exist in this repository.

The "Where it lives" and "How it is tested" columns name files in backticks. If code moves or a
test is renamed, this test fails until the controls table is updated, so the table cannot point
a reader at something that is not there.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[3]
CONTROLS: Final[Path] = REPO_ROOT / "docs" / "governance_controls.md"
CHECKED_COLUMNS: Final[tuple[str, ...]] = ("Where it lives", "How it is tested")
_BACKTICKS = re.compile(r"`([^`]+)`")
_BARE_FILE = re.compile(r"^(?:Makefile|\.?[\w.-]+\.(?:md|py|ts|tsx|yaml|yml|toml|example))$")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _table() -> tuple[list[str], list[list[str]]]:
    rows = [line for line in CONTROLS.read_text(encoding="utf-8").splitlines()
            if line.startswith("|")]  # fmt: skip
    header = _cells(rows[0])
    body = [_cells(r) for r in rows[2:]]  # rows[1] is the |---| separator
    return header, body


def _looks_like_path(span: str) -> bool:
    if " " in span or span.startswith("/"):  # endpoints, code such as `MAX_QUESTIONS = 6`
        return False
    return "/" in span or bool(_BARE_FILE.match(span))


def _paths() -> list[tuple[str, str]]:
    header, body = _table()
    columns = [header.index(name) for name in CHECKED_COLUMNS]
    found: list[tuple[str, str]] = []
    for row in body:
        for col in columns:
            for span in _BACKTICKS.findall(row[col]):
                if _looks_like_path(span):
                    found.append((row[0], span))
    return found


def test_the_controls_table_has_one_row_per_required_control() -> None:
    header, body = _table()
    assert header == ["Control", "What it does", "Where it lives", "How it is tested",
                      "Owner role"]  # fmt: skip
    assert len(body) >= 22
    assert all(len(row) == len(header) and all(row) for row in body)


def test_every_file_path_in_the_controls_table_exists() -> None:
    paths = _paths()
    assert len(paths) >= 40, "the path check found too few paths; the table format may have changed"
    missing = [f"{control}: {path}" for control, path in paths if not (REPO_ROOT / path).exists()]
    assert missing == [], "paths in docs/governance_controls.md that do not exist:\n" + "\n".join(
        missing
    )


def test_the_path_check_catches_a_missing_file() -> None:
    assert _looks_like_path("services/api/app/no_such_file.py")
    assert not (REPO_ROOT / "services/api/app/no_such_file.py").exists()
    assert not _looks_like_path("POST /api/admin/kill-switch")
    assert not _looks_like_path("MAX_QUESTIONS = 6")
    assert _looks_like_path("Makefile") and _looks_like_path(".env.example")
