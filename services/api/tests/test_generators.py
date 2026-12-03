"""Synthetic data generator: reproducible, and passes the T3 sanity checks."""

from datetime import date
from functools import lru_cache

from data.generators.generate import Dataset, checksum, generate, summary, validate


@lru_cache(maxsize=2)
def _dataset(seed: int) -> Dataset:
    return generate(seed, date(2026, 12, 3))


def test_same_seed_gives_same_checksum() -> None:
    first = checksum(generate(42, date(2026, 12, 3)))
    second = checksum(generate(42, date(2026, 12, 3)))
    assert first == second


def test_different_seed_gives_different_checksum() -> None:
    assert checksum(_dataset(42)) != checksum(_dataset(43))


def test_seed_42_counts() -> None:
    report = summary(_dataset(42))
    assert report["practitioners"] == 25
    assert report["patients"] == 5000
    assert report["appointments"] > 5000
    assert report["slots"] > report["appointments"]


def test_sanity_checks_pass_for_seed_42() -> None:
    assert validate(_dataset(42)) == []


def test_no_show_outcome_carries_signal() -> None:
    ds = _dataset(42)
    past = [
        a
        for a in ds.appointments
        if a.slot_start.date() < ds.as_of and a.status in ("completed", "no_show")
    ]
    with_reminder = [a for a in past if a.reminder_sent]
    without = [a for a in past if not a.reminder_sent and a.channel == "pre_booked"]
    rate_with = sum(a.status == "no_show" for a in with_reminder) / len(with_reminder)
    rate_without = sum(a.status == "no_show" for a in without) / len(without)
    assert rate_without > rate_with + 0.05


def test_today_queue_exists() -> None:
    ds = _dataset(42)
    today = [a for a in ds.appointments if a.slot_start.date() == ds.as_of]
    assert len(today) >= 20
    assert {a.status for a in today} <= {"arrived", "booked"}
