"""Deterministic question choices: the danger-sign checklist, the fixed questionnaire, candidates.

- Complaint groups (bank v4): code picks the groups a complaint belongs to (back pain,
  headache, fits...). The complaint's words decide first; the body-area tap adds groups only when
  the words match none. The checklist is wider: word groups plus body-area groups.
- Danger-sign checklist (CLAUDE.md §7): the first question of every session, right after the
  complaint and before any LLM call, in every mode (AI, fixed questionnaire, follow-up). One
  screen lists the 11 general danger signs, plus the safety questions of every group the
  complaint or the body-area tap points to (all of them when none is found), plus "None of
  these". Each ticked sign fires its rule. So red-flag recall never depends on which questions
  the AI picks. Nothing about the complaint ever removes a sign.
- Fixed questionnaire (CLAUDE.md §2, rule 7): used when the AI fails, the budget is used up or
  the kill switch is on. Up to 5 questions per body area after the checklist.
- Candidates: the unasked bank questions sent to the LLM. Questions of the complaint's groups, in
  phase order (1 easy opening, then 2 describe, then 3 deciding), only those whose "needs" words
  the patient used, never one the complaint already answers, and only for the leading 2-3
  clinics. Safety questions are never offered: the checklist already asked them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Final

from app.agent.facts import answered_question_ids, known_question_ids
from app.agent.schemas import NONE_OF_THESE, NOT_SURE_SIGN, TARGETS
from app.his_adapter.client import VisitView
from app.questions.bank import GENERAL_GROUP, Question, QuestionBank

FOLLOW_UP_WINDOW_DAYS: Final[int] = 30
MAX_CANDIDATES: Final[int] = 6

# The 11 general danger signs, on every checklist (question id, plain words). The specialist
# bank's duplicate safety questions are folded into these (see `covers` in the bank).
DANGER_SIGNS: Final[tuple[tuple[str, str], ...]] = (
    ("gm_10", "Struggling so badly to breathe that you cannot speak in full sentences"),
    ("gm_08", "Fainted or passed out"),
    ("gm_09", "Bleeding heavily, coughing up or vomiting blood, or black or bloody stools"),
    ("ca_09", "Chest pain that spreads to your arm, jaw, shoulder, neck or back"),
    ("ca_10", "Chest pain together with shortness of breath"),
    ("ns_01", "One side of your face has drooped"),
    ("ns_02", "Slurred speech, or people find it hard to understand you"),
    ("ns_03", "One side of your body is suddenly weak or numb"),
    ("ne_02", "A fit (seizure) that is still going on right now"),
    ("nh_07", "A sudden headache, like the worst headache of your life"),
    ("nh_08", "A stiff neck, along with a fever or a headache"),
)
DANGER_LABELS: Final[dict[str, str]] = {label: qid for qid, label in DANGER_SIGNS}
DANGER_QUESTION_IDS: Final[frozenset[str]] = frozenset(qid for qid, _ in DANGER_SIGNS)
DANGER_OPTIONS: Final[tuple[str, ...]] = (
    *(label for _, label in DANGER_SIGNS),
    NOT_SURE_SIGN,
    NONE_OF_THESE,
)


def group_signs(bank: QuestionBank) -> dict[str, list[tuple[str, str]]]:
    """group -> its own safety questions as (question id, checklist label)."""
    out: dict[str, list[tuple[str, str]]] = {}
    for q in bank.questions:
        if q.is_safety and q.id not in DANGER_QUESTION_IDS:
            for g in q.groups:
                out.setdefault(g, []).append((q.id, q.label or q.text))
    return out


def sign_labels(bank: QuestionBank) -> dict[str, str]:
    """Every checklist label (general and group signs) -> its question id."""
    labels = dict(DANGER_LABELS)
    for signs in group_signs(bank).values():
        labels |= {label: qid for qid, label in signs}
    return labels


def safety_question_ids(bank: QuestionBank) -> frozenset[str]:
    return frozenset(q.id for q in bank.questions if q.is_safety)


def complaint_groups(bank: QuestionBank, complaint: str, body_area: str) -> list[str]:
    """The groups this complaint belongs to, in bank order. The complaint's words decide first
    (any matching word brings a group in); the body-area tap adds groups only when the words
    match none."""
    by_words = [
        name
        for name, group in bank.groups.items()
        if re.search(group.match, complaint, re.IGNORECASE)
    ]
    if by_words:
        return by_words
    return [name for name, group in bank.groups.items() if body_area in group.areas]


def _checklist_groups(bank: QuestionBank, complaint: str, body_area: str) -> list[str]:
    """Groups whose danger signs go on the checklist. Wider than complaint_groups on purpose
    (it errs on asking): the word groups plus the body-area groups, or every group if none."""
    area = [name for name, group in bank.groups.items() if body_area in group.areas]
    groups = complaint_groups(bank, complaint, body_area)
    return [g for g in bank.groups if g in groups or g in area]


def checklist_signs(bank: QuestionBank, complaint: str, body_area: str) -> list[tuple[str, str]]:
    """The danger signs to ask: the 11 general ones, then each matching group's own signs (every
    group's when none matches). Never shortened by anything the complaint says."""
    by_group = group_signs(bank)
    groups = _checklist_groups(bank, complaint, body_area) or list(by_group)
    signs = list(DANGER_SIGNS)
    for g in groups:
        signs += [s for s in by_group.get(g, []) if s not in signs]
    return signs


def checklist_options(bank: QuestionBank, complaint: str, body_area: str) -> list[str]:
    signs = [label for _, label in checklist_signs(bank, complaint, body_area)]
    return [*signs, NOT_SURE_SIGN, NONE_OF_THESE]


# After the checklist: up to 5 questions per body area (no safety questions: already asked), in
# this order, skipping any about a body part the patient did not name (the general questions at
# the end of "back" and "arm" fill in, so an elbow is never asked shoulder questions).
FIXED_COUNT: Final[int] = 5
FIXED_QUESTIONS: Final[dict[str, tuple[str, ...]]] = {
    "head": ("hd_01", "hd_02", "hd_03", "hd_05", "st_02"),
    "chest": ("cd_01", "cd_02", "cd_03", "ca_05", "cd_04"),
    "abdomen": ("sm_02", "sm_01", "sm_03", "ur_01", "fc_02"),
    "back": ("ob_01", "ob_02", "ob_03", "ob_05", "on_02", "oj_03", "nv_02"),
    "arm": ("os_01", "os_02", "ow_03", "ow_04", "nv_01", "oj_03", "oi_04", "nv_02"),
    "leg": ("oj_02", "ol_02", "oj_01", "ol_01", "oj_03", "oj_04", "ol_03", "nv_01"),
    "general": ("fc_01", "fc_02", "fc_03", "gm_05", "sm_01"),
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


def fixed_questions(
    bank: QuestionBank, body_area: str, asked: Sequence[str], patient_text: str = ""
) -> list[Question]:
    """The fixed questionnaire still to ask (AI off): the area's first FIXED_COUNT questions that
    fit the patient's words, minus those already asked."""
    index = {q.id: q for q in bank.questions}
    order = FIXED_QUESTIONS.get(body_area, FIXED_QUESTIONS["general"])
    fitting = [index[qid] for qid in order if body_part_met(index[qid], patient_text)]
    return [q for q in fitting[:FIXED_COUNT] if q.id not in asked]


TOP_TARGETS: Final[int] = 3  # offer only questions for the leading 2-3 clinics
MIN_OFFERED: Final[int] = 3  # never offer the AI fewer than this (topped up from the rest)
_PRIOR_SHARE: Final[float] = 0.5  # the body-area tap counts half as much as a described symptom
_HINT_WEIGHT: Final[float] = 1.0


def covered_ids(bank: QuestionBank, asked: Sequence[str]) -> set[str]:
    """Asked questions plus their repeats: asking one "how long" (or "which side") question
    answers every other question about the same fact."""
    index = {q.id: q for q in bank.questions}
    facts = {index[q].fact for q in asked if q in index and index[q].fact}
    return set(asked) | {q.id for q in bank.questions if q.fact and q.fact in facts}


def needs_met(question: Question, patient_text: str) -> bool:
    """A "needs" question is offered only if the patient's words mention one of its words."""
    if not question.needs:
        return True
    return any(
        re.search(rf"\b{re.escape(word)}", patient_text, re.IGNORECASE) for word in question.needs
    )


def body_part_met(question: Question, patient_text: str) -> bool:
    """A question about one body part is offered only if the patient's words name it."""
    if question.body_part is None:
        return True
    return re.search(question.body_part, patient_text, re.IGNORECASE) is not None


def complaint_weights(bank: QuestionBank, body_area: str, complaint: str) -> dict[str, float]:
    """The starting guess before the AI has replied: half the body-area prior, plus the clinics
    of symptoms the complaint already describes ("tremor" points to movement and fits)."""
    prior = BODY_AREA_PRIOR.get(body_area, BODY_AREA_PRIOR["general"])
    weights = {t: w * _PRIOR_SHARE for t, w in prior.items()}
    index = {q.id: q for q in bank.questions}
    for qid in answered_question_ids(bank, complaint):
        separates = index[qid].separates
        for target in separates:
            weights[target] = weights.get(target, 0.0) + _HINT_WEIGHT / len(separates)
    return weights


def leading_targets(weights: Mapping[str, float], top: int = TOP_TARGETS) -> set[str]:
    """The top `top` targets by weight, plus any tied with the last one; zero weights never."""
    ranked = sorted((w for w in weights.values() if w > 0), reverse=True)
    if not ranked:
        return set()
    bar = ranked[min(top, len(ranked)) - 1]
    return {t for t, w in weights.items() if w >= bar and w > 0}


def _phase_rank(q: Question) -> int:
    return q.phase if isinstance(q.phase, int) else 9


def candidates(
    bank: QuestionBank,
    asked: Sequence[str],
    probs: Mapping[str, float] | None,
    body_area: str,
    limit: int = MAX_CANDIDATES,
    complaint: str = "",
    patient_text: str = "",
) -> list[Question]:
    """The questions offered to the LLM. Never a safety question (the checklist always asks
    those), never one the complaint already answers (app/agent/facts.py) or a repeat of an asked
    one, only "needs" questions whose words the patient used, and only body-part questions about
    a body part the patient named. Questions of the complaint's
    groups come first (all groups when none matches), in phase order: the lowest phase left is
    offered, topped up from the next phase to MIN_OFFERED. Within that, only questions for the
    leading 2-3 clinics (topped up from the rest)."""
    weights = probs or complaint_weights(bank, body_area, complaint)
    covered = covered_ids(bank, asked)
    known = known_question_ids(bank, complaint)
    words = f"{complaint} {patient_text}"
    groups = set(complaint_groups(bank, complaint, body_area))
    open_qs = [
        q
        for q in bank.questions
        if not q.is_safety
        and q.red_flag_id is None
        and GENERAL_GROUP not in q.groups
        and q.id not in covered
        and q.id not in known
        and needs_met(q, words)
        and body_part_met(q, words)
    ]
    in_groups = [q for q in open_qs if groups & set(q.groups)] if groups else []
    pool = in_groups or open_qs
    leading = leading_targets(weights)

    def score(item: tuple[int, Question]) -> tuple[int, float, int]:
        i, q = item
        return (_phase_rank(q), -sum(weights.get(t, 0.0) for t in q.separates), i)

    ranked = [q for _, q in sorted(enumerate(pool), key=score)]
    on_topic = [q for q in ranked if leading & set(q.separates)] or ranked
    rest = [q for q in ranked if q not in on_topic] + [q for q in open_qs if q not in pool]
    if not on_topic:
        return rest[:MIN_OFFERED]
    lowest = _phase_rank(on_topic[0])
    offered = [q for q in on_topic if _phase_rank(q) == lowest][:limit]
    for q in on_topic + rest:  # top up from the next phase, then the other clinics and groups
        if len(offered) >= MIN_OFFERED:
            break
        if q not in offered:
            offered.append(q)
    return offered


def follow_up_target(visits: Sequence[VisitView], today: date) -> str | None:
    """The routing target to ask about, if the latest fulfilled visit is 30 or fewer days ago."""
    fulfilled = [v for v in visits if v.status == "fulfilled"]
    if not fulfilled:
        return None
    latest = max(fulfilled, key=lambda v: v.date)
    if (today - latest.date).days > FOLLOW_UP_WINDOW_DAYS:
        return None
    return latest.target
