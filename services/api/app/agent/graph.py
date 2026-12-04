"""The intake state machine (CLAUDE.md §7): one LangGraph graph, Postgres checkpointer.

Flow after consent:

    start -> await_complaint -> screen --red flag--> emergency (stop: no more LLM calls)
                                   |
                                   +--checklist not asked yet--> danger_screen -> await_answer
                                   |   (all 11 danger signs, code only; a tick fires its rule)
             +---------------------+----------------------+
             | mode "follow_up"    | mode "ai"            | mode "fixed"
             v                     v                      v
      follow_up_next          next_step (1 LLM call)   fixed_next
       (book: no LLM)          |  ask -> await_answer    | ask -> await_answer
                               |  done -> summarise      | done -> fixed_summary
                               |  AI failed -> fixed_next
    await_answer -> screen (every answer is screened BEFORE any next LLM call)
    summarise (1 LLM call: the chief complaint only; the patient summary is built in code from
    the exact questions and answers; on failure fixed_summary) -> await_confirm -> book

Interrupts pause the graph for the kiosk: await_complaint, await_answer, await_confirm. Nodes
that pause do their side effects only after interrupt() returns, because LangGraph re-runs the
node from the start when it resumes.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Final, Literal, TypedDict
from uuid import UUID

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt

from app.agent.facts import duration_phrase, facts_for_prompt
from app.agent.guardrails import (
    NextStepContext,
    mentions_time,
    validate_chief_complaint,
    validate_next_step,
    words_not_from_patient,
)
from app.agent.questionnaire import (
    TOKEN_PREFIX,
    candidates,
    checklist_options,
    fixed_questions,
    safety_question_ids,
    sign_labels,
)
from app.agent.schemas import (
    COMPLAINT_QUESTION,
    DANGER_SCREEN_ID,
    DANGER_SCREEN_QUESTION,
    EARLY_STOP_PROBABILITY,
    FALLBACK_TARGET,
    FOLLOW_UP_ID,
    FREE_TEXT_ID,
    FREE_TEXT_QUESTION,
    LLM_TEMPERATURE,
    MAX_QUESTIONS,
    NEXT_STEP_JSON_SCHEMA,
    NONE_OF_THESE,
    NOT_SURE_SIGN,
    SUMMARY_JSON_SCHEMA,
    AnswerItem,
    ChiefComplaintReply,
    DoctorCard,
    NextStepReply,
    QuestionKind,
    QuestionStep,
    SummaryStep,
    response_format,
)
from app.agent.store import IntakeStore
from app.his_adapter.client import IST, HisClient, HisError
from app.llm.gateway import CallCapExceeded, Gateway, SessionBudget, TokenBudgetExceeded
from app.llm.prompts import Prompt
from app.llm.redaction import KnownPII
from app.questions.bank import NEUTRAL_OPTIONS, Question, QuestionBank
from app.safety.rules import UNSURE_SIGN_ID, RedFlagRules

log = logging.getLogger(__name__)

NEXT_STEP_MAX_TOKENS = 512
SUMMARY_MAX_TOKENS = 400
BOOKING_DAYS_AHEAD = 7


class IntakeState(TypedDict, total=False):
    session_id: str
    patient_id: str
    age: int | None
    sex: str | None
    follow_up_target: str | None
    follow_up_answer: str | None
    mode: str  # "ai" | "fixed" | "follow_up"
    fixed_reason: str | None
    body_area: str
    complaint: str
    turns: list[dict[str, Any]]
    pending: dict[str, Any] | None
    last_input: dict[str, Any] | None
    questions_asked: int
    danger_done: bool  # the danger-sign checklist was answered
    free_text_used: bool
    target_probs: dict[str, float] | None
    llm_calls: int
    tokens: int
    red_flag: list[dict[str, str]] | None
    priority: list[str] | None  # urgent signs (staff priority tag; no emergency screen)
    chief_complaint: str | None  # from the AI's stopping reply, checked against the patient's words
    routed_target: str | None
    confidence: float | None
    needs_review: bool
    review_reason: str | None
    summary: dict[str, Any] | None
    booking: dict[str, Any] | None
    status: str


def ist_today() -> date:
    return datetime.now(IST).date()


@dataclass
class AgentDeps:
    store: IntakeStore
    bank: QuestionBank
    rules: RedFlagRules
    gateway: Gateway | None
    his: Callable[[], HisClient]
    next_step_prompt: Prompt
    summary_prompt: Prompt
    today: Callable[[], date] = ist_today
    now: Callable[[], datetime] = field(default=lambda: datetime.now(IST))


# ---- helpers ----------------------------------------------------------------------------------


def _asked(state: IntakeState, safety_ids: frozenset[str] = frozenset()) -> list[str]:
    """Question ids already covered; the checklist covers every safety question."""
    asked = [t["question_id"] for t in state.get("turns", [])]
    if DANGER_SCREEN_ID in asked:
        asked += sorted(safety_ids)
    return asked


def _question_turns(state: IntakeState) -> list[dict[str, Any]]:
    skip = {"complaint", FOLLOW_UP_ID}
    return [t for t in state.get("turns", []) if t["question_id"] not in skip]


def _patient_text(state: IntakeState) -> str:
    parts = [state.get("complaint", "")] + [t["answer"] for t in _question_turns(state)]
    return " ".join(parts)


def _llm_payload(state: IntakeState) -> dict[str, Any]:
    return {
        "patient": {"age": state.get("age"), "sex": state.get("sex")},
        "body_area": state.get("body_area"),
        "complaint": state.get("complaint"),
        "answers": [
            {"question_id": t["question_id"], "question": t["question"], "answer": t["answer"]}
            for t in _question_turns(state)
        ],
    }


def _top(probs: dict[str, float]) -> tuple[str, float]:
    code = max(probs, key=lambda c: probs[c])
    return code, probs[code]


def _routing(probs: dict[str, float]) -> dict[str, Any]:
    """Early stop at EARLY_STOP_PROBABILITY; otherwise General Medicine, flagged for review."""
    code, value = _top(probs)
    if value >= EARLY_STOP_PROBABILITY:
        return {"routed_target": code, "confidence": value, "needs_review": False}
    return {
        "routed_target": FALLBACK_TARGET,
        "confidence": None,  # General Medicine was not the AI's pick; top2 keeps the numbers
        "needs_review": True,
        "review_reason": f"low confidence (top {code} {value:.2f})",
    }


_UNSURE_CHECKLIST: Final[str] = "unsure on danger sign: the danger-sign checklist"


def _priority_text(event: dict[str, str]) -> str:
    if event["rule_id"] == UNSURE_SIGN_ID:
        return event["matched"]  # already "unsure on danger sign: <question>"
    return f"{event['rule_id']} ({event['matched']})"


_NOT_AFFIRMED: Final[frozenset[str]] = frozenset(
    {"no", NONE_OF_THESE.lower(), *(o.lower() for o in NEUTRAL_OPTIONS)}
)


def _checked_chief(ai_text: str, state: IntakeState) -> str:
    """The AI's chief complaint if it uses only the patient's words and says nothing about how
    long or when (the duration field holds that, from the patient's own words); else the
    complaint text itself."""
    chief = ai_text.strip()
    extra = words_not_from_patient(chief, _patient_word_sources(state)) if chief else []
    time_word = mentions_time(chief)
    if not chief or extra or time_word:
        log.info(
            "intake: chief complaint from the complaint text (AI words: %s, time word: %s)",
            extra,
            time_word,
        )
        return str(state.get("complaint", ""))
    return chief


def _duration_from_answers(state: IntakeState, duration_ids: frozenset[str]) -> str | None:
    """The answer to a "how long" question (bank `fact: duration`); else, if the complaint
    already gave it plainly (so the question was not asked), the patient's own phrase."""
    for turn in _question_turns(state):
        if turn["question_id"] in duration_ids and turn["answer"] not in NEUTRAL_OPTIONS:
            return str(turn["answer"])  # never "Not sure": that is not a duration
    return duration_phrase(state.get("complaint", ""))


def _priority_review(
    state: IntakeState, needs_review: bool, reason: str | None
) -> tuple[bool, str | None]:
    """Urgent signs flag the session for staff, after any other reason (e.g. low confidence)."""
    priority = state.get("priority") or []
    if not priority:
        return needs_review, reason
    tag = "priority: " + "; ".join(priority)
    return True, f"{reason}; {tag}" if reason else tag


MIN_BANK_BEFORE_FREE_TEXT: Final[int] = 2


def _ai_questions_answered(state: IntakeState) -> int:
    """Questions answered after the checklist (bank, free text or fixed)."""
    return sum(1 for t in _question_turns(state) if t["question_id"] != DANGER_SCREEN_ID)


def _patient_word_sources(state: IntakeState) -> list[str]:
    """What the patient said or affirmed: the complaint, free-text and option answers, and the
    wording of questions answered Yes. A question answered No or Not sure adds nothing, and
    neither do checklist ticks: danger signs go on the doctor card as the red-flag result, never
    into the chief complaint (T9)."""
    sources = [state.get("complaint", "")]
    for t in _question_turns(state):
        answer = str(t["answer"])
        if t["question_id"] == DANGER_SCREEN_ID or answer.lower() in _NOT_AFFIRMED:
            continue
        sources.append(t["question"] if answer.lower() == "yes" else answer)
    return sources


def _card(
    state: IntakeState, routed: str, confidence: float | None, chief: str, duration: str | None
) -> DoctorCard:
    return DoctorCard(
        chief_complaint=chief,
        duration=duration,
        answers=[
            AnswerItem(question=t["question"], answer=t["answer"]) for t in _question_turns(state)
        ],
        red_flag_result=(
            "urgent: " + "; ".join(state.get("priority") or [])
            if state.get("priority")
            else "clear: no red-flag rule fired"
        ),
        routed_target=routed,
        confidence=round(confidence, 4) if confidence is not None else None,
        confirmed_by=None,
    )


DANGER_SIGNS_TICKED: Final[str] = "Danger signs you ticked:"


def render_summary(complaint: str, turns: list[dict[str, Any]]) -> str:
    """Built in code from the exact questions and answers, as asked: nothing generalised,
    nothing added, nothing about what was not asked. The checklist is one line: the signs the
    patient ticked, or "none"."""
    lines = [f'You told us: "{complaint}"']
    if turns:
        lines.append("Your answers:")
        for t in turns:
            if t["question_id"] == DANGER_SCREEN_ID:
                ticked = "none" if t["answer"] == NONE_OF_THESE else t["answer"]
                lines.append(f"- {DANGER_SIGNS_TICKED} {ticked}")
            else:
                lines.append(f"- {t['question']} {t['answer']}")
    lines.append("A staff member will check these details with you.")
    return "\n".join(lines)


def _patient_summary(state: IntakeState) -> str:
    return render_summary(state.get("complaint", ""), _question_turns(state))


def _top2(probs: dict[str, float] | None) -> list[dict[str, float | str]] | None:
    if not probs:
        return None
    ranked = sorted(probs.items(), key=lambda kv: -kv[1])[:2]
    return [{"target": code, "p": round(p, 4)} for code, p in ranked]


def flags_from_input(
    last: dict[str, Any], index: dict[str, Question], labels: dict[str, str], rules: RedFlagRules
) -> tuple[list[dict[str, str]], list[str]]:
    """The red-flag events (rule id, what matched) and urgent notes from the newest input. Code
    only, never the LLM. A ticked sign or a Yes to a danger-sign question fires its rule; free
    text runs the rules; "Not sure" (ticked, or tapped on a danger-sign question) is never a
    "No": it gives an urgent staff priority tag."""
    found: list[dict[str, str]] = []
    notes: list[str] = []  # urgent questions without a rule (e.g. weight loss)
    if last.get("kind") == "danger":
        for label in last.get("ticked") or []:
            if label == NOT_SURE_SIGN:  # never treated as "No": staff check right away
                found.append({"rule_id": UNSURE_SIGN_ID, "matched": _UNSURE_CHECKLIST})
                continue
            question = index[labels[label]]
            found.append({"rule_id": str(question.red_flag_id), "matched": f"Ticked: {label}"})
    elif last.get("kind") == "free_text":
        for hit in rules.check(str(last.get("text", ""))).hits:
            found.append({"rule_id": hit.rule_id, "matched": " + ".join(hit.matched)})
    elif last.get("kind") == "tap" and last.get("text") == "Not sure" and last.get("red_flag_id"):
        unsure = f"unsure on danger sign: {last.get('question')}"
        found.append({"rule_id": UNSURE_SIGN_ID, "matched": unsure})
    elif last.get("kind") == "tap" and last.get("text") == "Yes":
        if last.get("red_flag_id"):
            found.append(
                {
                    "rule_id": str(last["red_flag_id"]),
                    "matched": f"Yes to: {last.get('question')}",
                }
            )
        elif last.get("urgent"):
            notes.append(f"Yes to: {last.get('question')}")
    return found, notes


# ---- graph ------------------------------------------------------------------------------------


def build_graph(
    deps: AgentDeps, checkpointer: BaseCheckpointSaver[Any] | None
) -> CompiledStateGraph[IntakeState, None, IntakeState, IntakeState]:
    store, bank, rules = deps.store, deps.bank, deps.rules
    index = {q.id: q for q in bank.questions}
    safety_ids = safety_question_ids(bank)
    duration_ids = frozenset(q.id for q in bank.questions if q.fact == "duration")
    labels = sign_labels(bank)
    target_names = bank.targets
    rules_version = str(rules.version)

    async def add_turn(
        state: IntakeState, qid: str, question: str, answer: str
    ) -> list[dict[str, Any]]:
        turns = list(state.get("turns", []))
        n = len(turns) + 1
        turns.append({"n": n, "question_id": qid, "question": question, "answer": answer})
        await store.add_turn(state["session_id"], n, qid, question, answer)
        return turns

    async def known_pii(state: IntakeState) -> KnownPII:
        async with deps.his() as his:
            patient = await his.get_patient(patient_id=state["patient_id"])
        if patient is None:
            raise LookupError("patient not found in the HIS")
        return KnownPII(name=patient.name, phone=patient.phone, locality=patient.locality)

    def to_fixed(reason: str, extra: dict[str, Any] | None = None) -> Command[Any]:
        log.warning("intake: switching to the fixed questionnaire: %s", reason)
        update: dict[str, Any] = {"mode": "fixed", "fixed_reason": reason}
        return Command(update=update | (extra or {}), goto="fixed_next")

    def ask(
        question: Question | None,
        kind: QuestionKind,
        state: IntakeState,
        extra: dict[str, Any] | None = None,
    ) -> Command[Any]:
        """Pause for an answer. question=None asks the one free-form question."""
        step = QuestionStep(
            question_id=question.id if question else FREE_TEXT_ID,
            text=question.text if question else FREE_TEXT_QUESTION,
            options=list(question.options) if question else None,
            kind=kind,
            number=state.get("questions_asked", 0) + 1,
        )
        pending = {
            "step": step.model_dump(mode="json"),
            "red_flag_id": question.red_flag_id if question else None,
            "urgent": bool(question and question.urgent),
        }
        return Command(update={"pending": pending} | (extra or {}), goto="await_answer")

    # -- nodes --

    async def start(state: IntakeState) -> dict[str, Any]:
        update: dict[str, Any] = {
            "turns": [],
            "questions_asked": 0,
            "danger_done": False,
            "free_text_used": False,
            "llm_calls": 0,
            "tokens": 0,
            "needs_review": False,
            "status": "consented",
        }
        target, answer = state.get("follow_up_target"), state.get("follow_up_answer")
        if target and answer:
            question = f"Is this a follow-up for your {target_names.get(target, target)} visit?"
            await store.add_turn(state["session_id"], 1, FOLLOW_UP_ID, question, answer)
            update["turns"] = [
                {"n": 1, "question_id": FOLLOW_UP_ID, "question": question, "answer": answer}
            ]
        update["mode"] = "follow_up" if target and answer == "yes" else "ai"
        await store.record_metrics(state["session_id"], 0, rules_version)
        return update

    async def await_complaint(state: IntakeState) -> dict[str, Any]:
        value = interrupt({"type": "complaint"})
        body_area, text = str(value["body_area"]), str(value["text"])
        turns = await add_turn(
            state, "complaint", f"{COMPLAINT_QUESTION} (body area: {body_area})", text
        )
        await store.set_status(state["session_id"], "in_progress")
        return {
            "body_area": body_area,
            "complaint": text,
            "turns": turns,
            "last_input": {"kind": "free_text", "text": text},
            "status": "in_progress",
        }

    async def await_answer(state: IntakeState) -> dict[str, Any]:
        pending = state["pending"] or {}
        step = pending["step"]
        value = interrupt(step)
        asked = state.get("questions_asked", 0) + 1
        if step["question_id"] == DANGER_SCREEN_ID:
            ticked = [str(v) for v in value.get("selected") or [] if v != NONE_OF_THESE]
            answer = "; ".join(ticked) if ticked else NONE_OF_THESE
            turns = await add_turn(state, DANGER_SCREEN_ID, DANGER_SCREEN_QUESTION, answer)
            await store.record_metrics(state["session_id"], asked, rules_version)
            return {
                "turns": turns,
                "questions_asked": asked,
                "danger_done": True,
                "pending": None,
                "last_input": {"kind": "danger", "ticked": ticked},
            }
        answer = str(value["answer"])
        turns = await add_turn(state, step["question_id"], step["text"], answer)
        await store.record_metrics(state["session_id"], asked, rules_version)
        is_free = step["options"] is None
        return {
            "turns": turns,
            "questions_asked": asked,
            "free_text_used": state.get("free_text_used", False)
            or step["question_id"] == FREE_TEXT_ID,
            "pending": None,
            "last_input": {
                "kind": "free_text" if is_free else "tap",
                "text": answer,
                "question": step["text"],
                "red_flag_id": pending.get("red_flag_id"),
                "urgent": pending.get("urgent", False),
            },
        }

    async def screen(
        state: IntakeState,
    ) -> Command[
        Literal["emergency", "danger_screen", "follow_up_next", "fixed_next", "next_step"]
    ]:
        """Red-flag check (code, never the LLM) on the newest input, before any LLM call."""
        last = state.get("last_input") or {}
        found, notes = flags_from_input(last, index, labels, rules)
        events = [e for e in found if not rules.is_urgent(e["rule_id"])]
        if events:  # any emergency sign wins, urgent ones are recorded with it
            return Command(update={"red_flag": found}, goto="emergency")
        urgent = [e for e in found if rules.is_urgent(e["rule_id"])]
        update: dict[str, Any] = {}
        if urgent or notes:
            if urgent:
                await store.record_urgent(state["session_id"], urgent)
            priority = list(state.get("priority") or [])
            priority += [_priority_text(e) for e in urgent] + notes
            update["priority"] = priority
        if not state.get("danger_done"):
            return Command(update=update, goto="danger_screen")
        mode = state.get("mode", "ai")
        goto = {"follow_up": "follow_up_next", "fixed": "fixed_next"}.get(mode, "next_step")
        return Command(update=update, goto=goto)  # type: ignore[arg-type]

    async def emergency(state: IntakeState) -> dict[str, Any]:
        events = state.get("red_flag") or []
        await store.record_emergency(state["session_id"], events)
        await store.record_metrics(
            state["session_id"], state.get("questions_asked", 0), rules_version
        )
        return {"status": "emergency", "pending": None}

    async def danger_screen(state: IntakeState) -> Command[Literal["await_answer"]]:
        """The checklist of all danger signs: always the first question, asked by code."""
        step = QuestionStep(
            question_id=DANGER_SCREEN_ID,
            text=DANGER_SCREEN_QUESTION,
            options=checklist_options(
                bank, state.get("complaint", ""), state.get("body_area", "general")
            ),
            multi_select=True,
            kind="danger_screen",
            number=state.get("questions_asked", 0) + 1,
        )
        pending = {"step": step.model_dump(mode="json"), "red_flag_id": None}
        return Command(update={"pending": pending}, goto="await_answer")

    async def follow_up_next(state: IntakeState) -> Command[Literal["book"]]:
        """After the checklist came back clear: book the follow-up target (no LLM)."""
        target = str(state["follow_up_target"])
        duration = _duration_from_answers(state, duration_ids)
        card = _card(state, target, None, state.get("complaint", ""), duration)
        summary = _patient_summary(state)
        needs_review, reason = _priority_review(state, False, None)
        await store.save_summary(
            state["session_id"],
            routed_target=target,
            confidence=None,
            top2=None,
            needs_review=needs_review,
            review_reason=reason,
            patient_summary=summary,
            doctor_card=card.model_dump(mode="json"),
            status="awaiting_confirmation",
        )
        return Command(
            update={
                "routed_target": target,
                "confidence": None,
                "needs_review": needs_review,
                "review_reason": reason,
            },
            goto="book",
        )

    async def next_step(
        state: IntakeState,
    ) -> Command[Literal["await_answer", "summarise", "fixed_next"]]:
        probs = state.get("target_probs")
        if state.get("questions_asked", 0) >= MAX_QUESTIONS:
            routing = (
                _routing(probs)
                if probs
                else {
                    "routed_target": FALLBACK_TARGET,
                    "confidence": None,
                    "needs_review": True,
                    "review_reason": "question cap reached",
                }
            )
            return Command(update=routing, goto="summarise")
        if deps.gateway is None:
            return to_fixed("AI not configured")
        if await store.kill_switch_on():
            return to_fixed("kill switch on")
        try:
            pii = await known_pii(state)
        except (HisError, LookupError) as exc:
            return to_fixed(f"patient details unavailable for redaction: {type(exc).__name__}")

        asked = _asked(state, safety_ids)
        # The open question only after at least two bank questions (T9: it scored low early).
        free_available = (
            not state.get("free_text_used", False)
            and _ai_questions_answered(state) >= MIN_BANK_BEFORE_FREE_TEXT
        )
        offered = candidates(
            bank, asked, probs, state.get("body_area", "general"),
            complaint=state.get("complaint", ""),
            patient_text=" ".join(_patient_word_sources(state)),
        )  # fmt: skip
        payload = _llm_payload(state) | {
            "facts_known": facts_for_prompt(state.get("complaint", "")),
            "questions_left": MAX_QUESTIONS - state.get("questions_asked", 0),
            "free_text_available": free_available,
            "candidate_questions": [
                {"id": q.id, "text": q.text, "options": q.options} for q in offered
            ],
        }
        ctx = NextStepContext(
            frozenset(index), frozenset(asked), free_available, _patient_text(state)
        )
        budget = SessionBudget(
            UUID(state["session_id"]),
            calls=state.get("llm_calls", 0),
            tokens=state.get("tokens", 0),
        )
        try:
            result = await deps.gateway.complete(
                budget,
                deps.next_step_prompt,
                json.dumps(payload, ensure_ascii=False),
                pii=pii,
                max_tokens=NEXT_STEP_MAX_TOKENS,
                response_format=response_format("next_step", NEXT_STEP_JSON_SCHEMA),
                validate=lambda raw: validate_next_step(raw, ctx),
                temperature=LLM_TEMPERATURE,
            )
        except (CallCapExceeded, TokenBudgetExceeded):
            return to_fixed(
                "LLM budget used up", {"llm_calls": budget.calls, "tokens": budget.tokens}
            )
        except Exception as exc:  # LLMUnavailable or anything else: never dead-end the kiosk
            return to_fixed(
                f"AI failed: {type(exc).__name__}",
                {"llm_calls": budget.calls, "tokens": budget.tokens},
            )

        reply = result.parsed
        assert isinstance(reply, NextStepReply)
        new_probs = reply.target_probs.as_dict()
        update: dict[str, Any] = {
            "llm_calls": budget.calls,
            "tokens": budget.tokens,
            "target_probs": new_probs,
        }
        _, top = _top(new_probs)
        if reply.stop or top >= EARLY_STOP_PROBABILITY:
            # The stopping reply carries the chief complaint, so no separate summary call. It
            # must use only the patient's words; otherwise the complaint itself is used.
            chief = _checked_chief(reply.chief_complaint, state)
            update["chief_complaint"] = chief
            return Command(update=update | _routing(new_probs), goto="summarise")
        if reply.question_id == FREE_TEXT_ID:
            return ask(None, "free_text", state, update)
        return ask(index[reply.question_id], "bank", state, update)

    async def fixed_next(state: IntakeState) -> Command[Literal["await_answer", "fixed_summary"]]:
        remaining = fixed_questions(
            bank,
            state.get("body_area", "general"),
            _asked(state, safety_ids),
            " ".join(_patient_word_sources(state)),
        )
        if remaining and state.get("questions_asked", 0) < MAX_QUESTIONS:
            return ask(remaining[0], "fixed", state)
        return Command(goto="fixed_summary")

    async def summarise(state: IntakeState) -> Command[Literal["await_confirm", "fixed_summary"]]:
        chief = state.get("chief_complaint")
        if chief:  # already written with the AI's stopping reply
            card = _card(
                state, str(state["routed_target"]), state.get("confidence"), chief,
                _duration_from_answers(state, duration_ids),
            )  # fmt: skip
            return await finish_summary(state, _patient_summary(state), card, {})
        if deps.gateway is None or await store.kill_switch_on():
            return Command(goto="fixed_summary")
        try:
            pii = await known_pii(state)
        except (HisError, LookupError):
            return Command(goto="fixed_summary")
        patient_text = _patient_text(state)
        sources = _patient_word_sources(state)
        budget = SessionBudget(
            UUID(state["session_id"]),
            calls=state.get("llm_calls", 0),
            tokens=state.get("tokens", 0),
        )
        try:
            result = await deps.gateway.complete(
                budget,
                deps.summary_prompt,
                json.dumps(_llm_payload(state), ensure_ascii=False),
                pii=pii,
                max_tokens=SUMMARY_MAX_TOKENS,
                response_format=response_format("summary", SUMMARY_JSON_SCHEMA),
                validate=lambda raw: validate_chief_complaint(raw, patient_text, sources),
                temperature=LLM_TEMPERATURE,
            )
        except Exception as exc:  # budget, AI failure or guardrail: use the template summary
            log.warning("intake: summary falls back to the template: %s", type(exc).__name__)
            return Command(
                update={"llm_calls": budget.calls, "tokens": budget.tokens}, goto="fixed_summary"
            )
        reply = result.parsed
        assert isinstance(reply, ChiefComplaintReply)
        routed = str(state["routed_target"])
        card = _card(
            state,
            routed,
            state.get("confidence"),
            _checked_chief(reply.chief_complaint, state),
            _duration_from_answers(state, duration_ids),
        )
        return await finish_summary(
            state,
            _patient_summary(state),
            card,
            {"llm_calls": budget.calls, "tokens": budget.tokens},
        )

    async def fixed_summary(state: IntakeState) -> Command[Literal["await_confirm"]]:
        update: dict[str, Any] = {}
        if state.get("mode") == "fixed" or not state.get("routed_target"):
            update = {
                "routed_target": FALLBACK_TARGET,
                "confidence": None,
                "needs_review": True,
                "review_reason": "fixed questionnaire: "
                + (state.get("fixed_reason") or "AI unavailable"),
            }
        merged: IntakeState = state | update  # type: ignore[assignment]
        card = _card(
            merged,
            str(merged["routed_target"]),
            merged.get("confidence"),
            state.get("complaint", ""),
            _duration_from_answers(state, duration_ids),
        )
        return await finish_summary(merged, _patient_summary(state), card, update)

    async def finish_summary(
        state: IntakeState, text: str, card: DoctorCard, update: dict[str, Any]
    ) -> Command[Any]:
        routed = card.routed_target
        needs_review, reason = _priority_review(
            state, bool(state.get("needs_review")), state.get("review_reason")
        )
        update = update | {"needs_review": needs_review, "review_reason": reason}
        await store.save_summary(
            state["session_id"],
            routed_target=routed,
            confidence=state.get("confidence"),
            top2=_top2(state.get("target_probs")),
            needs_review=needs_review,
            review_reason=reason,
            patient_summary=text,
            doctor_card=card.model_dump(mode="json"),
            status="awaiting_confirmation",
        )
        step = SummaryStep(
            patient_summary=text,
            routed_target=routed,
            routed_target_name=target_names.get(routed, routed),
            needs_review=needs_review,
        ).model_dump(mode="json")
        return Command(
            update=update | {"summary": step, "status": "awaiting_confirmation"},
            goto="await_confirm",
        )

    async def await_confirm(state: IntakeState) -> dict[str, Any]:
        interrupt(state["summary"])
        return {}

    async def book(state: IntakeState) -> dict[str, Any]:
        target = str(state["routed_target"])
        token_no = await store.next_token_no(TOKEN_PREFIX.get(target, "GM"))
        slot: dict[str, Any] | None = None
        review: str | None = None
        try:
            async with deps.his() as his:
                slot = await _book_first_free(his, target, state["patient_id"], deps)
        except HisError as exc:
            log.warning("intake: booking failed: %s", type(exc).__name__)
        if slot is None:
            review = "no slot booked: staff to assign a time"
        await store.save_booking(
            state["session_id"], token_no, slot["id"] if slot else None, review
        )
        qr = f"OPD1|{state['session_id']}|{token_no}|{slot['id'] if slot else '-'}"
        return {
            "status": "booked",
            "booking": {"token_no": token_no, "slot": slot, "qr_payload": qr},
        }

    builder: StateGraph[IntakeState, None, IntakeState, IntakeState] = StateGraph(IntakeState)
    for name, fn in (
        ("start", start),
        ("await_complaint", await_complaint),
        ("await_answer", await_answer),
        ("screen", screen),
        ("danger_screen", danger_screen),
        ("emergency", emergency),
        ("follow_up_next", follow_up_next),
        ("next_step", next_step),
        ("fixed_next", fixed_next),
        ("summarise", summarise),
        ("fixed_summary", fixed_summary),
        ("await_confirm", await_confirm),
        ("book", book),
    ):
        builder.add_node(name, fn)
    builder.add_edge(START, "start")
    builder.add_edge("start", "await_complaint")
    builder.add_edge("await_complaint", "screen")
    builder.add_edge("await_answer", "screen")
    builder.add_edge("emergency", END)
    builder.add_edge("await_confirm", "book")
    builder.add_edge("book", END)
    return builder.compile(checkpointer=checkpointer)


async def _book_first_free(
    his: HisClient, target: str, patient_id: str, deps: AgentDeps
) -> dict[str, Any] | None:
    now = deps.now()
    for offset in range(BOOKING_DAYS_AHEAD):
        day = deps.today() + timedelta(days=offset)
        for slot in await his.find_slots(target, day):
            if slot.start <= now:
                continue
            try:
                await his.book_appointment(slot.id, patient_id, channel="walk_in")
            except HisError:
                continue  # taken in the meantime: try the next one
            return {
                "id": slot.id,
                "start": slot.start.isoformat(),
                "practitioner_name": slot.practitioner_name,
            }
    return None
