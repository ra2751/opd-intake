"""No-show model (T10): features, time split, release gate, reasons, fallback rules."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import cache

import pytest
from data.generators.generate import generate

from app.ml.features import FEATURES, IST, AppointmentRow, build_examples, feature_values
from app.ml.gate import (
    MAX_ECE,
    MIN_AUC,
    Bin,
    Evaluation,
    brier,
    ece,
    evaluate,
    release_gate,
    reliability,
)
from app.ml.model import (
    MODEL_HIGH_RISK,
    RULES_VERSION,
    NoShowModel,
    RulesScorer,
    suggestion,
)
from app.ml.train import TrainResult, reliability_svg, report_markdown, train

AS_OF = date(2026, 12, 3)


def _t(day: date, hour: int = 10) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=IST)


def _row(
    i: int, status: str, slot: date, *, booked: date | None = None, **kw: object
) -> AppointmentRow:
    defaults: dict[str, object] = {
        "patient_id": "p1",
        "channel": "pre_booked",
        "reminder_sent": True,
        "age": 40,
        "distance_band": "near",
    }
    defaults |= kw
    return AppointmentRow(
        id=f"a{i}",
        status=status,
        booked_at=_t(booked or slot - timedelta(days=3), 9),
        slot_start=_t(slot),
        **defaults,  # type: ignore[arg-type]
    )


@cache
def _history() -> tuple[AppointmentRow, ...]:
    ds = generate()
    patients = {p.id: p for p in ds.patients}
    return tuple(
        AppointmentRow(
            id=str(a.id),
            patient_id=str(a.patient_id),
            status=a.status,
            channel=a.channel,
            booked_at=a.booked_at,
            slot_start=a.slot_start,
            reminder_sent=a.reminder_sent,
            age=patients[a.patient_id].age,
            distance_band=patients[a.patient_id].distance_band,
        )
        for a in ds.appointments
    )


@cache
def _trained() -> TrainResult:
    return train(_history(), AS_OF)


# ---- features ----


def test_age_and_sex_are_not_model_inputs() -> None:
    assert not {"age", "sex", "age_band"} & set(FEATURES)


def test_prior_no_shows_count_only_earlier_visits() -> None:
    d = date(2026, 9, 1)
    rows = [
        _row(1, "no_show", d),
        _row(2, "completed", d + timedelta(days=10)),
        _row(3, "no_show", d + timedelta(days=20)),
        _row(4, "completed", d + timedelta(days=30)),
    ]
    by_id = {e.row.id: e for e in build_examples(rows)}
    assert [by_id[f"a{i}"].prior_no_shows_raw for i in (1, 2, 3, 4)] == [0, 1, 1, 2]


def test_cancelled_visits_are_not_training_examples() -> None:
    rows = [_row(1, "cancelled", date(2026, 9, 1)), _row(2, "completed", date(2026, 9, 2))]
    assert [e.row.id for e in build_examples(rows)] == ["a2"]


def test_feature_values_are_plain_numbers() -> None:
    row = _row(1, "booked", date(2026, 12, 5), booked=date(2026, 11, 21), reminder_sent=False,
               distance_band="far")  # fmt: skip
    values = feature_values(row, prior_no_shows=5)
    assert values["lead_days"] == 14 and values["prior_no_shows"] == 3  # capped at 3
    assert values["no_reminder"] == 1 and values["distance_far"] == 1
    assert values["saturday"] == 1  # 5 Dec 2026 is a Saturday


# ---- training ----


def test_split_is_by_time_and_the_model_never_sees_the_test_months() -> None:
    r = _trained()
    assert r.test_start == AS_OF - timedelta(days=42)
    assert r.train_rows > 4 * r.test_rows / 2 and r.test_rows >= 500
    assert r.evaluation.rows == r.test_rows


def test_training_is_deterministic_and_versioned() -> None:
    again = train(_history(), AS_OF)
    assert again.model.version == _trained().model.version
    assert _trained().model.version.startswith("noshow-lr-20261203-")


def test_auc_brier_and_calibration_are_reported() -> None:
    ev = _trained().evaluation
    assert ev.auc is not None and 0.5 < ev.auc < 1
    assert 0 < ev.brier < ev.brier_baseline * 1.05
    assert len(ev.bins) == 10 and ev.ece >= 0


def test_weights_point_the_expected_way() -> None:
    w = _trained().model.weights
    assert w["prior_no_shows"] > 0 and w["no_reminder"] > 0 and w["lead_days"] > 0
    assert w["distance_far"] > w["distance_mid"]


def test_fairness_covers_age_and_distance_bands() -> None:
    f = _trained().fairness
    assert [g["group"] for g in f["age_band"]] == ["1-17", "18-39", "40-59", "60+"]
    assert [g["group"] for g in f["distance_band"]] == ["far", "mid", "near"]
    assert sum(g["n"] for g in f["age_band"]) == _trained().test_rows


def test_report_and_plot_render() -> None:
    r = _trained()
    md = report_markdown(r, activated=False, active_before=None)
    assert "AUC" in md and "Brier" in md and "Fairness by age band" in md
    assert "rules-v1" in md
    svg = reliability_svg(r.evaluation)
    assert svg.startswith("<svg") and svg.count("<circle") == 10


# ---- release gate ----


def _ev(auc: float | None, ece_value: float, skill: float = 0.05, rows: int = 2000) -> Evaluation:
    return Evaluation(rows=rows, no_shows=200, base_rate_train=0.1, auc=auc, brier=0.09,
                      brier_baseline=0.1, brier_skill=skill, ece=ece_value, bins=[])  # fmt: skip


@pytest.mark.parametrize(
    ("ev", "passed"),
    [
        (_ev(MIN_AUC, MAX_ECE), True),
        (_ev(MIN_AUC - 0.001, 0.01), False),  # ranks too weakly
        (_ev(0.80, MAX_ECE + 0.001), False),  # badly calibrated
        (_ev(0.80, 0.01, skill=-0.01), False),  # worse than guessing the average
        (_ev(0.80, 0.01, rows=100), False),  # too few test rows to trust
        (_ev(None, 0.01), False),
    ],
)
def test_release_gate_needs_both_accuracy_and_calibration(ev: Evaluation, passed: bool) -> None:
    assert release_gate(ev).passed is passed


def test_gate_matches_the_trained_numbers() -> None:
    r = _trained()
    ev = r.evaluation
    expected = ev.auc is not None and ev.auc >= MIN_AUC and ev.ece <= MAX_ECE
    assert r.gate.passed is (expected and ev.brier_skill >= 0)


def test_metric_helpers() -> None:
    assert brier([1, 0], [1.0, 0.0]) == 0 and brier([1, 0], [0.0, 1.0]) == 1
    bins = reliability([0, 0, 1, 1], [0.1, 0.1, 0.9, 0.9], bins=2)
    assert bins == [Bin(2, 0.1, 0.0), Bin(2, 0.9, 1.0)]
    assert ece(bins) == pytest.approx(0.1)
    assert evaluate([0, 1, 0, 1], [0.2, 0.8, 0.3, 0.7], 0.5).auc == 1.0


# ---- reasons and scorers ----

MODEL = NoShowModel(
    version="noshow-lr-test",
    intercept=-3.0,
    weights={"lead_days": 0.03, "prior_no_shows": 0.6, "no_reminder": 1.1, "walk_in": -0.05,
             "monday": 0.1, "saturday": 0.3, "distance_mid": 0.1, "distance_far": 0.5},
    means={"lead_days": 5.0, "prior_no_shows": 0.2, "no_reminder": 0.4, "walk_in": 0.2,
           "monday": 0.17, "saturday": 0.17, "distance_mid": 0.4, "distance_far": 0.25},
)  # fmt: skip


def test_reasons_are_plain_language_and_at_most_three() -> None:
    row = _row(1, "booked", date(2026, 12, 7), booked=date(2026, 11, 23), reminder_sent=True,
               distance_band="far")  # fmt: skip
    s = MODEL.score(feature_values(row, prior_no_shows=2), prior_no_shows_raw=2)
    assert s.reasons == ["missed twice before", "lives far from the hospital",
                         "booked 14 days ahead"]  # fmt: skip
    assert s.method == "model" and s.version == "noshow-lr-test" and 0 < s.risk < 1


def test_absent_features_are_never_given_as_reasons() -> None:
    row = _row(1, "booked", date(2026, 12, 8), booked=date(2026, 12, 6))  # a Tuesday, near
    s = MODEL.score(feature_values(row, 0), 0)
    assert s.reasons == [] and not s.high_risk


def test_model_round_trips_through_stored_params() -> None:
    again = NoShowModel.from_params(MODEL.version, MODEL.to_params())
    assert again == MODEL
    bad = MODEL.to_params() | {"features": ["lead_days"]}
    with pytest.raises(ValueError, match="different features"):
        NoShowModel.from_params("x", bad)


def test_rules_fallback_counts_four_simple_signs() -> None:
    row = _row(1, "booked", date(2026, 12, 20), booked=date(2026, 12, 1), reminder_sent=False,
               distance_band="far")  # fmt: skip
    s = RulesScorer().score(feature_values(row, 1), 1)
    assert s.method == "rules" and s.version == RULES_VERSION and s.risk == 1.0 and s.high_risk
    assert s.reasons == ["missed once before", "booked 19 days ahead", "no reminder sent yet"]
    calm = RulesScorer().score(feature_values(_row(2, "booked", date(2026, 12, 8)), 0), 0)
    assert calm.risk == 0 and not calm.high_risk and calm.reasons == []


def test_suggestion_is_a_reminder_never_a_refusal() -> None:
    for sent in (True, False):
        text = suggestion(sent).lower()
        assert "remind" in text or "confirm" in text
        assert not any(w in text for w in ("overbook", "cancel", "refuse", "deny"))
    assert 0 < MODEL_HIGH_RISK < 1
