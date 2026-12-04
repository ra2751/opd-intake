"""The no-show scorers: the logistic-regression model and the simple-rules fallback (T10).

A trained model is a handful of numbers (intercept, one weight per feature, the training means),
stored as JSON in app.noshow_models. Scoring is plain Python, so the API does not load
scikit-learn or any pickled file.

Reasons are the features that push this appointment's risk up the most compared with an average
appointment (weight x (value - average)), written in plain words.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final, Protocol

from app.ml.features import FEATURES

RULES_VERSION: Final[str] = "rules-v1"
RULES_HIGH_RISK: Final[float] = 0.5  # 2 of the 4 rules
MODEL_HIGH_RISK: Final[float] = 0.20  # about twice the average no-show rate (11%)


@dataclass(frozen=True)
class Score:
    risk: float  # model: a probability; rules: share of the 4 rules that apply (not a probability)
    version: str
    method: str  # "model" | "rules"
    high_risk: bool
    reasons: list[str]


class Scorer(Protocol):
    @property
    def version(self) -> str: ...

    def score(self, features: dict[str, float], prior_no_shows_raw: int) -> Score: ...


def reason_text(name: str, features: dict[str, float], prior_no_shows_raw: int) -> str:
    if name == "lead_days":
        return f"booked {int(features['lead_days'])} days ahead"
    if name == "prior_no_shows":
        n = prior_no_shows_raw
        return f"missed {'once' if n == 1 else 'twice' if n == 2 else f'{n} times'} before"
    texts = {
        "no_reminder": "no reminder sent yet",
        "walk_in": "same-day walk-in",
        "monday": "appointment on a Monday",
        "saturday": "appointment on a Saturday",
        "distance_mid": "lives a medium distance from the hospital",
        "distance_far": "lives far from the hospital",
    }
    return texts[name]


@dataclass(frozen=True)
class NoShowModel:
    version: str
    intercept: float
    weights: dict[str, float]
    means: dict[str, float]
    high_risk_threshold: float = MODEL_HIGH_RISK

    def probability(self, features: dict[str, float]) -> float:
        z = self.intercept + sum(self.weights[n] * features[n] for n in FEATURES)
        return 1.0 / (1.0 + math.exp(-z))

    def reasons(
        self, features: dict[str, float], prior_no_shows_raw: int, top: int = 3
    ) -> list[str]:
        pushes = {n: self.weights[n] * (features[n] - self.means[n]) for n in FEATURES}
        # Only features that raise the risk and are actually present (not "absent but rarer").
        up = [n for n, push in pushes.items() if push > 0 and features[n] > self.means[n]]
        up.sort(key=lambda n: pushes[n], reverse=True)
        return [reason_text(n, features, prior_no_shows_raw) for n in up[:top]]

    def score(self, features: dict[str, float], prior_no_shows_raw: int) -> Score:
        p = self.probability(features)
        return Score(
            risk=round(p, 4),
            version=self.version,
            method="model",
            high_risk=p >= self.high_risk_threshold,
            reasons=self.reasons(features, prior_no_shows_raw),
        )

    def to_params(self) -> dict[str, Any]:
        return {
            "features": list(FEATURES),
            "intercept": self.intercept,
            "weights": self.weights,
            "means": self.means,
            "high_risk_threshold": self.high_risk_threshold,
        }

    @classmethod
    def from_params(cls, version: str, params: dict[str, Any]) -> NoShowModel:
        if list(params["features"]) != list(FEATURES):
            raise ValueError("stored model was trained on different features")
        return cls(
            version=version,
            intercept=float(params["intercept"]),
            weights={k: float(v) for k, v in params["weights"].items()},
            means={k: float(v) for k, v in params["means"].items()},
            high_risk_threshold=float(params["high_risk_threshold"]),
        )


class RulesScorer:
    """Fallback when no model has passed the release gate. Four simple rules, each one point."""

    version = RULES_VERSION

    def score(self, features: dict[str, float], prior_no_shows_raw: int) -> Score:
        rules = {
            "prior_no_shows": features["prior_no_shows"] >= 1,
            "lead_days": features["lead_days"] >= 14,
            "no_reminder": features["no_reminder"] == 1 and features["walk_in"] == 0,
            "distance_far": features["distance_far"] == 1,
        }
        hits = [n for n, hit in rules.items() if hit]
        risk = len(hits) / len(rules)
        return Score(
            risk=risk,
            version=self.version,
            method="rules",
            high_risk=risk >= RULES_HIGH_RISK,
            reasons=[reason_text(n, features, prior_no_shows_raw) for n in hits[:3]],
        )


def suggestion(reminder_sent: bool) -> str:
    """What the manager can do. Never overbooking or refusing a slot: reminders only."""
    if reminder_sent:
        return "Reminder already sent: call the patient to confirm the visit."
    return "Send a reminder (SMS or call) today."
