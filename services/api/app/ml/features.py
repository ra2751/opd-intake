"""Features for the no-show model (T10), built the same way for training and for scoring.

Every feature is known when the appointment is booked or the day before it, so nothing from the
visit itself leaks in. Age and sex are NOT model inputs; they are used only to check fairness.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Final

IST: Final = timezone(timedelta(hours=5, minutes=30))
MAX_LEAD_DAYS: Final[int] = 60
MAX_PRIOR_NO_SHOWS: Final[int] = 3

# Model inputs, in a fixed order. Each is a number; yes/no features are 1 or 0.
FEATURES: Final[tuple[str, ...]] = (
    "lead_days",  # days between booking and the visit (capped at 60)
    "prior_no_shows",  # earlier missed appointments (capped at 3)
    "no_reminder",  # 1 if no reminder has been sent
    "walk_in",  # 1 for a same-day walk-in
    "monday",
    "saturday",
    "distance_mid",
    "distance_far",
)

OUTCOMES: Final[frozenset[str]] = frozenset({"completed", "no_show"})  # cancelled is left out


@dataclass(frozen=True)
class AppointmentRow:
    """One appointment as read from his.appointments joined to his.patients."""

    id: str
    patient_id: str
    status: str
    channel: str
    booked_at: datetime
    slot_start: datetime
    reminder_sent: bool
    age: int | None
    distance_band: str | None


@dataclass(frozen=True)
class Example:
    row: AppointmentRow
    features: dict[str, float]
    prior_no_shows_raw: int  # uncapped, for the plain-language reason

    @property
    def label(self) -> int:
        return 1 if self.row.status == "no_show" else 0


def lead_days(booked_at: datetime, slot_start: datetime) -> int:
    days = (slot_start.astimezone(IST).date() - booked_at.astimezone(IST).date()).days
    return max(0, min(days, MAX_LEAD_DAYS))


def feature_values(row: AppointmentRow, prior_no_shows: int) -> dict[str, float]:
    weekday = row.slot_start.astimezone(IST).weekday()
    return {
        "lead_days": float(lead_days(row.booked_at, row.slot_start)),
        "prior_no_shows": float(min(prior_no_shows, MAX_PRIOR_NO_SHOWS)),
        "no_reminder": 0.0 if row.reminder_sent else 1.0,
        "walk_in": 1.0 if row.channel == "walk_in" else 0.0,
        "monday": 1.0 if weekday == 0 else 0.0,
        "saturday": 1.0 if weekday == 5 else 0.0,
        "distance_mid": 1.0 if row.distance_band == "mid" else 0.0,
        "distance_far": 1.0 if row.distance_band == "far" else 0.0,
    }


def build_examples(
    history: Iterable[AppointmentRow], targets: Sequence[AppointmentRow] | None = None
) -> list[Example]:
    """Examples for `targets` (default: every appointment in `history` with an outcome).

    Prior no-shows count only the patient's no-shows whose slot started before this one, so a
    training example never sees its own future.
    """
    by_patient: dict[str, list[AppointmentRow]] = defaultdict(list)
    for row in history:
        by_patient[row.patient_id].append(row)
    no_show_starts = {
        pid: sorted(r.slot_start for r in rows if r.status == "no_show")
        for pid, rows in by_patient.items()
    }
    chosen = (
        targets
        if targets is not None
        else [r for rows in by_patient.values() for r in rows if r.status in OUTCOMES]
    )
    examples = []
    for row in chosen:
        prior = sum(1 for start in no_show_starts.get(row.patient_id, []) if start < row.slot_start)
        examples.append(Example(row, feature_values(row, prior), prior))
    examples.sort(key=lambda e: (e.row.slot_start, e.row.id))
    return examples


def matrix(examples: Sequence[Example]) -> list[list[float]]:
    return [[e.features[name] for name in FEATURES] for e in examples]
