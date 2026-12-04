"""The eval reports and the no-show model card, read for the manager console (T12 Part B).

The paid eval run (`make eval-real`, and CI on every push that touches the AI) writes a
markdown report to evals/reports/ with a gate table. The console reads those files, so every
eval number on screen comes from a report, never from code. Only real-provider reports count:
the free scripted run is a code test, not a measure of the AI.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from app.questions.bank import REPO_ROOT

REPORTS_DIR: Final[Path] = REPO_ROOT / "evals" / "reports"
MODEL_CARD: Final[Path] = REPO_ROOT / "docs" / "model_card_noshow.md"

_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})-(?:(\d{4})-)?real-([0-9a-f]{7,40})(\+dirty)?\.md$")
_ROW = re.compile(r"^\|\s*(?P<label>[^|]+?)\s*\|\s*(?P<value>[^|]+?)\s*\|\s*(?P<gate>[^|]+?)\s*\|"
                  r"\s*(?P<result>[^|]+?)\s*\|\s*$")  # fmt: skip
_WAIVER = re.compile(r"waived \((W-\d+)\)")
_CHARS_MAX: Final[int] = 400_000  # a report is well under this; refuse anything odd


@dataclass(frozen=True)
class GateRow:
    label: str
    value: float | None
    gate: str
    result: str  # passed | failed | waived
    waiver: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "label": self.label, "value": self.value, "gate": self.gate,
            "result": self.result, "waiver": self.waiver,
        }  # fmt: skip


@dataclass(frozen=True)
class EvalReport:
    name: str
    date: str  # YYYY-MM-DD HH:MM (or the date only, for early reports)
    git_sha: str
    passed: bool  # the release decision: every gate passed or has an active waiver
    gates: tuple[GateRow, ...]

    def gate(self, label: str) -> GateRow | None:
        return next((g for g in self.gates if g.label.lower() == label.lower()), None)

    def summary(self) -> dict[str, Any]:
        return {
            "name": self.name, "date": self.date, "git_sha": self.git_sha,
            "passed": self.passed, "gates": [g.as_dict() for g in self.gates],
        }  # fmt: skip


def _number(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None  # "n/a"


def _result(text: str) -> tuple[str, str | None]:
    plain = text.strip().strip("*").lower()
    if plain == "yes":
        return "passed", None
    waived = _WAIVER.search(text)
    if waived:
        return "waived", waived.group(1)
    return "failed", None


def parse_report(name: str, markdown: str) -> EvalReport | None:
    """The gate table of one report; None if the file is not a real-provider eval report."""
    found = _NAME.match(name)
    if not found:
        return None
    day, hhmm, sha, _ = found.groups()
    date = f"{day} {hhmm[:2]}:{hhmm[2:]}" if hhmm else day
    gates: list[GateRow] = []
    in_table = False
    for line in markdown.splitlines():
        if line.startswith("## "):
            in_table = line.strip() == "## Gates"
            continue
        row = _ROW.match(line) if in_table else None
        if row is None or row["label"] in {"Metric", "---"} or set(row["label"]) <= {"-"}:
            continue
        result, waiver = _result(row["result"])
        gates.append(GateRow(row["label"], _number(row["value"]), row["gate"], result, waiver))
    if not gates:
        return None
    passed = "**Result: PASS**" in markdown or all(g.result != "failed" for g in gates)
    return EvalReport(name, date, sha, passed, tuple(gates))


def real_reports(directory: Path = REPORTS_DIR) -> list[EvalReport]:
    """Every real-provider eval report, newest first."""
    if not directory.is_dir():
        return []
    reports = []
    for path in directory.glob("*-real-*.md"):
        if path.stat().st_size > _CHARS_MAX:
            continue
        report = parse_report(path.name, path.read_text(encoding="utf-8"))
        if report is not None:
            reports.append(report)
    return sorted(reports, key=lambda r: (r.date, r.name), reverse=True)


def report_text(name: str, directory: Path = REPORTS_DIR) -> str | None:
    """One report's markdown, by file name only (no paths: nothing outside the directory)."""
    if not _NAME.match(name):
        return None
    path = directory / name
    return path.read_text(encoding="utf-8") if path.is_file() else None


def model_card_text(path: Path = MODEL_CARD) -> str | None:
    return path.read_text(encoding="utf-8") if path.is_file() else None
