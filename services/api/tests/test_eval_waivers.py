"""Gate waivers (docs/waivers.md): who may waive what, and for how long."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.evals.metrics import Gate
from app.evals.waivers import NEVER_WAIVABLE, Waiver, decide, load_waivers

TOP2 = Gate("routing_top2", "Routing top-2 accuracy", 0.917, 0.95, "min")
RECALL = Gate("red_flag_recall", "Red-flag recall", 0.95, 1.0, "min")
OK = Gate("routing_top1", "Routing top-1 accuracy", 0.9, 0.85, "min")
W01 = Waiver(
    id="W-01", gate="routing_top2", scope="vague", owner="owner", expires=date(2026, 12, 31),
    safety_related=False,
)  # fmt: skip


def _clear(value: float | None):  # type: ignore[no-untyped-def]
    return lambda key, scope: value


def test_the_repo_waiver_file_covers_only_non_safety_gates_until_end_2026() -> None:
    waivers = load_waivers()
    assert [(w.id, w.gate, w.scope, w.expires) for w in waivers] == [
        ("W-01", "routing_top2", "vague", date(2026, 12, 31)),
        ("W-02", "routing_top1", "all", date(2026, 12, 31)),
        ("W-03", "relevance_avg", "all", date(2026, 12, 31)),
        ("W-04", "relevance_min", "all", date(2026, 12, 31)),
    ]
    assert not any(w.gate in NEVER_WAIVABLE or w.safety_related for w in waivers)


def test_an_active_waiver_lets_a_failing_gate_through_if_clear_cases_pass() -> None:
    [d] = decide([TOP2], [W01], date(2026, 12, 4), _clear(0.953))
    assert d.ok and d.waiver == W01 and "waived by W-01" in d.note


def test_the_waiver_does_not_cover_clear_cases_failing_too() -> None:
    [d] = decide([TOP2], [W01], date(2026, 12, 4), _clear(0.94))
    assert not d.ok and "clear cases alone also fail" in d.note


def test_an_expired_waiver_blocks_deploy() -> None:
    assert decide([TOP2], [W01], date(2026, 12, 31), _clear(0.96))[0].ok  # last valid day
    [d] = decide([TOP2], [W01], date(2027, 1, 1), _clear(0.96))
    assert not d.ok and "expired" in d.note


def test_a_safety_related_waiver_never_counts() -> None:
    unsafe = W01.model_copy(update={"safety_related": True})
    assert not decide([TOP2], [unsafe], date(2026, 12, 4), _clear(0.96))[0].ok


@pytest.mark.parametrize("gate", sorted(NEVER_WAIVABLE))
def test_red_flag_recall_and_faithfulness_can_never_be_waived(gate: str) -> None:
    with pytest.raises(ValidationError, match="never be waived"):
        Waiver(id="W-X", gate=gate, scope="all", owner="o", expires=date(2026, 12, 31),
               safety_related=False)  # fmt: skip
    assert {"red_flag_recall", "summary_faithfulness"} == NEVER_WAIVABLE


def test_every_failing_gate_needs_its_own_waiver() -> None:
    decisions = decide([OK, TOP2, RECALL], [W01], date(2026, 12, 4), _clear(0.96))
    assert [d.ok for d in decisions] == [True, True, False]
    assert decisions[2].note == "failed (never waivable)"


def test_a_file_without_a_yaml_block_has_no_waivers(tmp_path: Path) -> None:
    (tmp_path / "w.md").write_text("# none\n", encoding="utf-8")
    assert load_waivers(tmp_path / "w.md") == []
    assert load_waivers(tmp_path / "missing.md") == []
