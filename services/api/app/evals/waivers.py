"""Gate waivers (docs/waivers.md): a failing gate may be waived for a limited time.

Deploy proceeds only if every failing gate has an active waiver. Red-flag recall and summary
faithfulness can never be waived, and neither can any waiver marked safety-related.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict, field_validator

from app.evals.metrics import Gate
from app.questions.bank import REPO_ROOT

WAIVERS_PATH: Final[Path] = REPO_ROOT / "docs" / "waivers.md"
NEVER_WAIVABLE: Final[frozenset[str]] = frozenset({"red_flag_recall", "summary_faithfulness"})


class Waiver(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    gate: str
    scope: Literal["all", "vague"]
    owner: str
    expires: date
    safety_related: bool

    @field_validator("gate")
    @classmethod
    def _waivable(cls, gate: str) -> str:
        if gate in NEVER_WAIVABLE:
            raise ValueError(f"{gate} can never be waived")
        return gate

    def active(self, today: date) -> bool:
        return today <= self.expires and not self.safety_related


def load_waivers(path: Path = WAIVERS_PATH) -> list[Waiver]:
    """The YAML block in docs/waivers.md. A missing file means no waivers."""
    if not path.exists():
        return []
    found = re.search(r"```yaml\n(.*?)```", path.read_text(encoding="utf-8"), re.DOTALL)
    if not found:
        return []
    data = yaml.safe_load(found.group(1)) or {}
    return [Waiver.model_validate(w) for w in data.get("waivers") or []]


@dataclass(frozen=True)
class GateDecision:
    gate: Gate
    waiver: Waiver | None  # the active waiver covering this failing gate, if any
    note: str  # why it is or is not waived

    @property
    def ok(self) -> bool:
        return self.gate.passed or self.waiver is not None


def decide(
    gates: Sequence[Gate],
    waivers: Sequence[Waiver],
    today: date,
    scoped_value: Callable[[str, str], float | None],
) -> list[GateDecision]:
    """For each gate: passed, waived (with the waiver), or failed. `scoped_value(gate, scope)`
    gives the gate's value on the waiver's scope check (e.g. clear cases only)."""
    by_gate: Mapping[str, list[Waiver]] = {
        g.key: [w for w in waivers if w.gate == g.key] for g in gates
    }
    out = []
    for g in gates:
        if g.passed:
            out.append(GateDecision(g, None, "passed"))
            continue
        if g.key in NEVER_WAIVABLE:
            out.append(GateDecision(g, None, "failed (never waivable)"))
            continue
        note, chosen = "failed (no waiver)", None
        for w in by_gate[g.key]:
            if not w.active(today):
                note = f"failed ({w.id} expired {w.expires})"
                continue
            if w.scope == "vague":
                value = scoped_value(g.key, "clear")
                check = Gate(g.key, g.label, value, g.threshold, g.direction)
                if not check.passed:
                    note = f"failed ({w.id}: clear cases alone also fail, {value})"
                    continue
            chosen, note = w, f"waived by {w.id} until {w.expires} (owner: {w.owner})"
            break
        out.append(GateDecision(g, chosen, note))
    return out
