"""Deterministic question choices: the fixed questionnaire, the follow-up screen, LLM candidates.

- Fixed questionnaire (CLAUDE.md §2, rule 7): used when the AI fails, the budget is used up or
  the kill switch is on. A short list per body area, red-flag questions first, from the bank.
- Follow-up screen (CLAUDE.md §7): before a follow-up booking, the red-flag questions of the
  visit's routing target are asked, plus two general ones (severe breathlessness, fainting) so
  that targets with no red-flag questions of their own (Orthopaedics) are still screened. A Yes
  tap fires the rule.
- Candidates: the unasked bank questions sent to the LLM, ranked by the current probabilities
  (or a body-area prior on the first turn), so each prompt stays small.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Final

from app.agent.schemas import TARGETS
from app.his_adapter.client import VisitView
from app.questions.bank import Question, QuestionBank

FOLLOW_UP_WINDOW_DAYS: Final[int] = 30
MAX_CANDIDATES: Final[int] = 6
# Asked on every follow-up screen, whatever the target: severe breathlessness, fainting.
FOLLOW_UP_GENERAL_SCREEN: Final[tuple[str, ...]] = ("gm_10", "gm_08")

FIXED_QUESTIONS: Final[dict[str, tuple[str, ...]]] = {
    "head": ("nh_07", "ns_03", "nh_08", "ne_02", "gm_07", "nh_01"),
    "chest": ("ca_09", "ca_10", "gm_10", "gm_07", "ca_01", "ca_05"),
    "abdomen": ("gm_09", "gm_08", "gm_07", "gm_03", "gm_01", "gm_04"),
    "back": ("ns_03", "gm_07", "or_04", "or_02", "nn_05", "nn_01"),
    "arm": ("ns_03", "gm_07", "or_01", "or_02", "or_05", "nn_05"),
    "leg": ("ns_03", "gm_07", "or_01", "or_02", "or_05", "nn_05"),
    "general": ("gm_08", "gm_10", "gm_09", "gm_07", "gm_01", "gm_05"),
}

# First-turn weights by body area, used only to rank candidate questions.
BODY_AREA_PRIOR: Final[dict[str, dict[str, float]]] = {
    "head": {"NEURO_HEADACHE": 0.4, "NEURO_STROKE": 0.2, "NEURO_EPILEPSY": 0.2, "GM": 0.2},
    "chest": {"CARDIO": 0.6, "GM": 0.4},
    "abdomen": {"GM": 1.0},
    "back": {"ORTHO": 0.5, "NEURO_NEUROMUSCULAR": 0.5},
    "arm": {"ORTHO": 0.4, "NEURO_NEUROMUSCULAR": 0.2, "NEURO_MOVEMENT": 0.2, "NEURO_STROKE": 0.2},
    "leg": {"ORTHO": 0.4, "NEURO_NEUROMUSCULAR": 0.2, "NEURO_MOVEMENT": 0.2, "NEURO_STROKE": 0.2},
    "general": {code: 1 / len(TARGETS) for code in TARGETS},
}

TOKEN_PREFIX: Final[dict[str, str]] = {
    "GM": "GM",
    "ORTHO": "OR",
    "CARDIO": "CA",
    "NEURO_STROKE": "NS",
    "NEURO_EPILEPSY": "NE",
    "NEURO_MOVEMENT": "NM",
    "NEURO_HEADACHE": "NH",
    "NEURO_NEUROMUSCULAR": "NN",
}


def fixed_questions(bank: QuestionBank, body_area: str, asked: Sequence[str]) -> list[Question]:
    index = {q.id: q for q in bank.questions}
    order = FIXED_QUESTIONS.get(body_area, FIXED_QUESTIONS["general"])
    return [index[qid] for qid in order if qid not in asked]


def follow_up_screen(bank: QuestionBank, target: str, asked: Sequence[str]) -> list[Question]:
    """The target's red-flag questions, then the general ones every follow-up gets."""
    own = [q for q in bank.questions if q.red_flag_id is not None and target in q.separates]
    index = {q.id: q for q in bank.questions}
    general = [index[qid] for qid in FOLLOW_UP_GENERAL_SCREEN]
    screen = own + [q for q in general if q not in own]
    return [q for q in screen if q.id not in asked]


def candidates(
    bank: QuestionBank,
    asked: Sequence[str],
    probs: Mapping[str, float] | None,
    body_area: str,
    limit: int = MAX_CANDIDATES,
) -> list[Question]:
    """The questions offered to the LLM, most useful first. Among equally useful questions the
    red-flag ones come first, so a short list still lets the LLM ask about danger signs."""
    weights = probs or BODY_AREA_PRIOR.get(body_area, BODY_AREA_PRIOR["general"])
    unasked = [q for q in bank.questions if q.id not in asked]
    ranked = sorted(
        enumerate(unasked),
        key=lambda item: (
            -sum(weights.get(t, 0.0) for t in item[1].separates),
            item[1].red_flag_id is None,
            item[0],
        ),
    )
    return [q for _, q in ranked[:limit]]


def follow_up_target(visits: Sequence[VisitView], today: date) -> str | None:
    """The routing target to ask about, if the latest fulfilled visit is 30 or fewer days ago."""
    fulfilled = [v for v in visits if v.status == "fulfilled"]
    if not fulfilled:
        return None
    latest = max(fulfilled, key=lambda v: v.date)
    if (today - latest.date).days > FOLLOW_UP_WINDOW_DAYS:
        return None
    return latest.target
