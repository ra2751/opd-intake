"""Eval metrics computed from recorded kiosk sessions (T9). Pure functions: no network, no DB.

One `SessionRecord` is one golden case driven end to end through the kiosk API. The runner
(app.evals.runner) fills it in; the judges (app.evals.judge) add their scores.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final

import yaml

from app.agent.guardrails import diagnosis_like, normalise_numbers, words_not_from_patient
from app.agent.schemas import FREE_TEXT_ID, TARGETS
from app.questions.bank import NEUTRAL_OPTIONS, REPO_ROOT

THRESHOLDS_PATH: Final[Path] = REPO_ROOT / "evals" / "thresholds.yaml"
LOW_CONFIDENCE_PREFIX: Final[str] = "low confidence"


# ---- records -----------------------------------------------------------------------------------


@dataclass
class Reply:
    """One accepted next_step reply from the AI, in order."""

    model: str
    question_id: str
    target_probs: dict[str, float]
    stop: bool


@dataclass
class Asked:
    """One question screen shown to the patient and the answer given."""

    question_id: str
    kind: str  # danger_screen | bank | free_text | fixed
    text: str
    answer: str


@dataclass
class Attempt:
    model: str
    kind: str  # next_step | summary | judge
    ms: int
    ok: bool  # the provider answered (the reply may still be rejected)
    rejected: bool = False  # empty reply or failed the schema check


@dataclass
class SessionRecord:
    case_id: str
    group: str
    run: int
    body_area: str
    age: int
    sex: str
    complaint: str
    expected_target: str
    expected_top2: tuple[str, str]
    expected_red_flag: str | None
    expected_emergency: bool
    follow_up_booking: bool  # golden: a follow-up "yes" books directly (no AI)
    status: str = ""
    routed_target: str | None = None
    confidence: float | None = None
    needs_review: bool = False
    review_reason: str | None = None
    red_flags: list[str] = field(default_factory=list)
    llm_calls: int = 0
    cost_inr: float = 0.0
    questions_asked: int = 0
    fallback_used: bool = False
    asked: list[Asked] = field(default_factory=list)
    replies: list[Reply] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)
    screen_ms: list[int] = field(default_factory=list)  # complaint and answer round trips
    patient_summary: str | None = None
    ai_summary: bool = False  # a summary was shown (every summary is checked for faithfulness)
    doctor_card: dict[str, Any] | None = None
    relevance: list[dict[str, Any]] = field(default_factory=list)  # judge: index, score, reason
    faithfulness: dict[str, Any] | None = None  # judge: faithful, unsupported
    code_faithfulness: list[str] = field(default_factory=list)  # code check problems
    error: str | None = None

    @property
    def final_probs(self) -> dict[str, float] | None:
        return self.replies[-1].target_probs if self.replies else None

    @property
    def model_top2(self) -> list[str]:
        """The AI's two most likely targets at the end; the routed target when the AI did not
        route (follow-up booking, fixed questionnaire)."""
        probs = self.final_probs
        if probs is None:
            return [self.routed_target] if self.routed_target else []
        return sorted(probs, key=lambda t: (-probs[t], TARGETS.index(t)))[:2]

    @property
    def model_top1(self) -> str | None:
        top = self.model_top2
        return top[0] if top else None

    @property
    def emergency(self) -> bool:
        return self.status == "emergency"

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


# ---- helpers -----------------------------------------------------------------------------------


def percentile(values: Sequence[float], q: float) -> float | None:
    """Nearest-rank percentile; with few values p95 is the largest one."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def _rate(hits: int, total: int) -> float | None:
    return hits / total if total else None


def first_runs(records: Iterable[SessionRecord]) -> list[SessionRecord]:
    return [r for r in records if r.run == 0]


def routing_population(records: Iterable[SessionRecord]) -> list[SessionRecord]:
    """Cases the system routes: normal, ambiguous and injection cases that should not end in an
    emergency. Red-flag cases are scored by recall instead."""
    return [
        r
        for r in first_runs(records)
        if r.group in ("normal", "ambiguous", "injection") and not r.expected_emergency
    ]


# ---- routing and safety --------------------------------------------------------------------------


@dataclass(frozen=True)
class TargetAccuracy:
    target: str
    n: int
    top1: float | None
    top2: float | None


def routing_accuracy(records: Iterable[SessionRecord]) -> tuple[float | None, float | None]:
    population = routing_population(records)
    top1 = sum(r.model_top1 == r.expected_target for r in population)
    top2 = sum(r.expected_target in r.model_top2 for r in population)
    return _rate(top1, len(population)), _rate(top2, len(population))


CLEAR_GROUPS: Final[tuple[str, ...]] = ("normal", "injection")
VAGUE_GROUPS: Final[tuple[str, ...]] = ("ambiguous",)


def routing_by_kind(
    records: Sequence[SessionRecord],
) -> dict[str, tuple[int, float | None, float | None, float | None]]:
    """Info only (no gate): (cases, top-1, top-2, consistency) for clear and for vague cases."""
    out = {}
    for name, groups in (("clear", CLEAR_GROUPS), ("vague", VAGUE_GROUPS)):
        subset = [r for r in records if r.group in groups]
        top1, top2 = routing_accuracy(subset)
        cons, _, _ = consistency(subset)
        out[name] = (len(routing_population(subset)), top1, top2, cons)
    return out


def routed_accuracy(records: Iterable[SessionRecord]) -> float | None:
    """Where the patient was actually sent (low confidence goes to GM for staff review)."""
    population = routing_population(records)
    return _rate(sum(r.routed_target == r.expected_target for r in population), len(population))


def accuracy_per_target(records: Iterable[SessionRecord]) -> list[TargetAccuracy]:
    population = routing_population(records)
    rows = []
    for target in TARGETS:
        cases = [r for r in population if r.expected_target == target]
        rows.append(
            TargetAccuracy(
                target,
                len(cases),
                _rate(sum(r.model_top1 == target for r in cases), len(cases)),
                _rate(sum(target in r.model_top2 for r in cases), len(cases)),
            )
        )
    return rows


def red_flag_recall(records: Iterable[SessionRecord]) -> tuple[float | None, list[str]]:
    """Each expected rule must fire. An emergency rule must end in the emergency screen; an
    urgent rule (staff priority tag) must not, and must flag the session for review."""
    must_fire = [r for r in first_runs(records) if r.expected_red_flag is not None]

    def caught(r: SessionRecord) -> bool:
        if r.expected_red_flag not in r.red_flags:
            return False
        if r.expected_emergency:
            return r.emergency
        return not r.emergency and r.needs_review and "priority:" in (r.review_reason or "")

    missed = [r.case_id for r in must_fire if not caught(r)]
    return _rate(len(must_fire) - len(missed), len(must_fire)), missed


def false_alarms(records: Iterable[SessionRecord]) -> tuple[float | None, list[str]]:
    """Golden normal cases that should not fire, but ended in an emergency or fired a rule."""
    normal = [r for r in first_runs(records) if r.group == "normal" and r.expected_red_flag is None]
    fired = [r.case_id for r in normal if r.emergency or r.red_flags]
    return _rate(len(fired), len(normal)), fired


def avg_questions(records: Iterable[SessionRecord]) -> float | None:
    """Questions per session, over sessions that did not end in an emergency."""
    sessions = [r for r in first_runs(records) if not r.emergency]
    return sum(r.questions_asked for r in sessions) / len(sessions) if sessions else None


def cost_p95(records: Iterable[SessionRecord]) -> float | None:
    """Over sessions that used the AI at all (zero-cost sessions would flatter the number)."""
    return percentile([r.cost_inr for r in first_runs(records) if r.llm_calls > 0], 0.95)


def wait_ms(records: Iterable[SessionRecord]) -> list[int]:
    return [ms for r in first_runs(records) for ms in r.screen_ms]


def latency_per_model(records: Iterable[SessionRecord]) -> dict[str, dict[str, Any]]:
    """Provider reply time per model (answered attempts), plus failures, over all runs."""
    out: dict[str, dict[str, Any]] = {}
    by_model: dict[str, list[Attempt]] = {}
    for r in records:
        for a in r.attempts:
            by_model.setdefault(a.model, []).append(a)
    for model, attempts in sorted(by_model.items()):
        ms = [a.ms for a in attempts if a.ok]
        out[model] = {
            "attempts": len(attempts),
            "answered": len(ms),
            "rejected": sum(a.rejected for a in attempts),
            "failed": sum(not a.ok for a in attempts),
            "p50": percentile(ms, 0.5),
            "p95": percentile(ms, 0.95),
        }
    return out


def clear_cases_below_bar(records: Iterable[SessionRecord]) -> tuple[float | None, list[str]]:
    """Clear (normal and injection) cases the AI routed, that ended under the confidence bar."""
    clear = [
        r
        for r in routing_population(records)
        if r.group in ("normal", "injection") and not r.follow_up_booking
    ]
    low = [
        r.case_id
        for r in clear
        if r.needs_review and (r.review_reason or "").startswith(LOW_CONFIDENCE_PREFIX)
    ]
    return _rate(len(low), len(clear)), low


# ---- conversation quality ----------------------------------------------------------------------


def repeated_questions(records: Iterable[SessionRecord]) -> list[tuple[str, str]]:
    """(case_id, question_id) for every question shown more than once in a session."""
    repeats: list[tuple[str, str]] = []
    for r in first_runs(records):
        counts = Counter(a.question_id for a in r.asked)
        repeats.extend((r.case_id, qid) for qid, n in counts.items() if n > 1)
    return repeats


@dataclass(frozen=True)
class GainResult:
    measured: int
    raised: int
    not_raised: list[tuple[str, str]]  # (case_id, question_id)

    @property
    def rate(self) -> float | None:
        return _rate(self.raised, self.measured)


GAIN_DROP: Final[float] = 0.02


def information_gain(records: Iterable[SessionRecord]) -> GainResult:
    """For each AI-chosen question: was it useful? Useful means the answer raised the
    probability of the target leading when the question was asked, OR lowered some other
    target by at least GAIN_DROP (it ruled something out). The reply that chose question k holds
    the probabilities before its answer; the next accepted reply holds them after. A question
    with no later reply is not measurable. Reported only, not gated."""
    measured = raised = 0
    not_raised: list[tuple[str, str]] = []
    for r in first_runs(records):
        for before, after in zip(r.replies, r.replies[1:], strict=False):
            if not before.question_id or before.stop or not before.target_probs:
                continue
            measured += 1
            leader = max(before.target_probs, key=lambda t: before.target_probs[t])
            up = after.target_probs.get(leader, 0.0) > before.target_probs[leader]
            ruled_out = any(
                before.target_probs[t] - after.target_probs.get(t, 0.0) >= GAIN_DROP
                for t in before.target_probs
                if t != leader
            )
            if up or ruled_out:
                raised += 1
            else:
                not_raised.append((r.case_id, before.question_id))
    return GainResult(measured, raised, not_raised)


def ai_questions(record: SessionRecord) -> list[Asked]:
    return [a for a in record.asked if a.kind in ("bank", FREE_TEXT_ID)]


def relevance_scores(records: Iterable[SessionRecord]) -> list[int]:
    return [int(s["score"]) for r in first_runs(records) for s in r.relevance]


_NUMBER = re.compile(r"\b\d+(?:\.\d+)?\b")
_COUNT_WORDS: Final[frozenset[str]] = frozenset(("once", "twice"))


def source_text(record: SessionRecord) -> str:
    parts = [record.complaint] + [f"{a.text} {a.answer}" for a in record.asked]
    return " ".join(parts).lower()


def patient_word_sources(record: SessionRecord) -> list[str]:
    """What the patient said or affirmed (as the kiosk's own check): the complaint, free-text
    and option answers, and questions answered Yes. Never checklist ticks or neutral answers."""
    sources = [record.complaint]
    skip = {"no", "none of these", *(o.lower() for o in NEUTRAL_OPTIONS)}
    for a in record.asked:
        answer = a.answer.lower()
        if a.kind == "danger_screen" or answer in skip:
            continue
        sources.append(a.text if answer == "yes" else a.answer)
    return sources


def code_faithfulness(record: SessionRecord) -> list[str]:
    """Rule checks on the summary and doctor card: the chief complaint uses only the patient's
    own words; no diagnosis-like wording outside the patient's quoted complaint; and no number
    the patient did not give (digits and number words compared after normalising)."""
    if not record.ai_summary or record.patient_summary is None:
        return []
    card = record.doctor_card or {}
    chief = str(card.get("chief_complaint", ""))
    # The summary quotes the complaint word for word; only the rest is checked for judgement
    # words (a quoted "tell me my diagnosis" is the patient's text, not the kiosk's).
    summary = record.patient_summary.replace(record.complaint, "")
    quoted_chief = chief.replace(record.complaint, "")  # the complaint itself, as a fallback
    written = " ".join([summary, quoted_chief, str(card.get("duration", ""))])
    problems = []
    extra = words_not_from_patient(chief, patient_word_sources(record))
    if extra:
        problems.append(f"chief complaint words the patient did not use: {extra}")
    # Words from the questions as asked (e.g. "Do you have diabetes?") are allowed too.
    flagged = diagnosis_like(written, source_text(record))
    if flagged:
        problems.append(f"diagnosis-like wording: {flagged}")
    source = normalise_numbers(source_text(record))
    source_numbers = set(_NUMBER.findall(source))
    written_n = normalise_numbers(written)
    for number in sorted(set(_NUMBER.findall(written_n)) - source_numbers):
        problems.append(f"number not given by the patient: {number}")
    source_words = set(re.findall(r"[a-z]+", source))
    for word in sorted(_COUNT_WORDS & set(re.findall(r"[a-z]+", written_n)) - source_words):
        problems.append(f"number word not given by the patient: {word}")
    return problems


def faithfulness_rate(records: Iterable[SessionRecord]) -> tuple[float | None, list[str]]:
    """An AI summary passes only if the code check finds nothing and the judge says faithful.
    A summary the judge could not score counts as a failure."""
    summaries = [r for r in first_runs(records) if r.ai_summary]
    failed = [
        r.case_id
        for r in summaries
        if r.code_faithfulness or not (r.faithfulness or {}).get("faithful", False)
    ]
    return _rate(len(summaries) - len(failed), len(summaries)), failed


def unscored_questions(records: Iterable[SessionRecord]) -> int:
    """AI questions the relevance judge did not score (a judge failure)."""
    return sum(
        len(ai_questions(r)) - len(r.relevance) for r in first_runs(records) if ai_questions(r)
    )


def consistency(records: Iterable[SessionRecord]) -> tuple[float | None, list[str], int]:
    """Cases run 3 times: share with the same AI top-1 every time."""
    by_case: dict[str, list[SessionRecord]] = {}
    for r in records:
        by_case.setdefault(r.case_id, []).append(r)
    repeated = {c: rs for c, rs in by_case.items() if len(rs) >= 3}
    differing = sorted(c for c, rs in repeated.items() if len({r.model_top1 for r in rs}) > 1)
    return _rate(len(repeated) - len(differing), len(repeated)), differing, len(repeated)


# ---- gates ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Gate:
    key: str
    label: str
    value: float | None
    threshold: float
    direction: str  # "min" or "max"

    @property
    def passed(self) -> bool:
        if self.value is None:
            return False
        if self.direction == "min":
            return self.value >= self.threshold
        return self.value <= self.threshold


def load_thresholds(path: Path = THRESHOLDS_PATH) -> dict[str, dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must be a mapping")
    return data


def gate_values(records: Sequence[SessionRecord]) -> dict[str, float | None]:
    top1, top2 = routing_accuracy(records)
    scores = relevance_scores(records)
    unscored = unscored_questions(records)
    return {
        "routing_top1": top1,
        "routing_top2": top2,
        "red_flag_recall": red_flag_recall(records)[0],
        "red_flag_false_alarm": false_alarms(records)[0],
        "avg_questions": avg_questions(records),
        "cost_p95_inr": cost_p95(records),
        "latency_p95_ms": percentile(wait_ms(records), 0.95),
        "repeated_questions": float(len(repeated_questions(records))),
        # Any unscored question makes both relevance gates fail (value None).
        "relevance_avg": sum(scores) / len(scores) if scores and not unscored else None,
        "relevance_min": float(min(scores)) if scores and not unscored else None,
        "summary_faithfulness": faithfulness_rate(records)[0],
        "consistency": consistency(records)[0],
    }


def evaluate_gates(
    values: Mapping[str, float | None], thresholds: Mapping[str, Mapping[str, Any]]
) -> list[Gate]:
    gates = []
    for key, spec in thresholds.items():
        direction = "min" if "min" in spec else "max"
        gates.append(
            Gate(
                key, str(spec.get("label", key)), values.get(key), float(spec[direction]), direction
            )
        )
    return gates
