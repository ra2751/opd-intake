"""Drive golden cases end to end through the real kiosk API and record what happened (T9).

Each worker runs its own API server (a thread) on the LOCAL database as the app_runtime role,
with its own recorder: every provider attempt (model, time, outcome) and every accepted AI reply
(question chosen, probabilities). Workers run cases one at a time, so a recorder only ever holds
one session. Eval patients, their visit histories and slots are created with fake details.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import random
import threading
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Final

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agent.demo import (
    SUMMARY_TEXT,
    ScriptedLLM,
    add_past_visit,
    ensure_patient,
    ensure_slots,
    golden_responder,
    pick_answer,
    run_patient,
    serve,
    session_facts,
)
from app.agent.graph import ist_today
from app.agent.guardrails import parse_json_object
from app.agent.runtime import GatewayFactory
from app.config import ConfigError, LangfuseSettings, LLMSettings, read_env
from app.evals.metrics import Asked, Attempt, Reply, SessionRecord
from app.llm.gateway import Gateway, Tracer, provider_completion
from app.llm.metrics import DbMetricsSink
from app.llm.tracing import LangfuseTracer
from app.main import create_app
from app.questions.bank import REPO_ROOT
from app.questions.golden import Case, load_holdout
from app.safety.rules import load_rules

log = logging.getLogger(__name__)

BOOKING_DAYS: Final[int] = 7  # booking looks this many days ahead
CONSISTENCY_RUNS: Final[int] = 3
CONSISTENCY_MIX: Final[dict[str, int]] = {"normal": 12, "ambiguous": 6, "injection": 2}
CONSISTENCY_SEED: Final[int] = 9
_HIS_STATUS: Final[dict[str, str]] = {
    "fulfilled": "completed",
    "noshow": "no_show",
    "cancelled": "cancelled",
}
_SEX: Final[dict[str, str]] = {"M": "male", "F": "female"}


def case_phone(index: int) -> str:
    return f"+9190003{index:05d}"


def _golden_body_area() -> Callable[[str], str]:
    """The golden set's body-area rule (complaint words only), from data/golden_set/build.py."""
    path = REPO_ROOT / "data" / "golden_set" / "build.py"
    spec = importlib.util.spec_from_file_location("golden_build", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rule: Callable[[str], str] = module.body_area
    return rule


def holdout_cases() -> list[Case]:
    """The held-out normal complaints as kiosk sessions, for the fair relevance check only
    (never tuned on, never in a gate). No scripted answers: every question gets the default."""
    area = _golden_body_area()
    cases = []
    for i, h in enumerate(c for c in load_holdout() if not c.expect_red_flag):
        second = "GM" if h.expected_target != "GM" else "ORTHO"
        cases.append(
            Case(
                case_id=h.id,
                group="holdout",
                age=40 + i % 30,
                sex="F" if i % 2 else "M",
                body_area=area(h.complaint),  # type: ignore[arg-type]  # one of the 7 areas
                complaint=h.complaint,
                answers={},
                expected_target=h.expected_target,
                expected_top2=(h.expected_target, second),
            )
        )
    return cases


def consistency_cases(cases: Sequence[Case]) -> list[str]:
    """20 cases for the 3-run consistency check: a fixed, seeded sample of cases the AI routes
    (no follow-up and no expected emergency), 12 normal, 6 ambiguous and 2 injection."""
    rng = random.Random(CONSISTENCY_SEED)
    chosen: list[str] = []
    for group, count in CONSISTENCY_MIX.items():
        pool = [
            c.case_id
            for c in cases
            if c.group == group and c.follow_up is None and c.expected_red_flag is None
        ]
        chosen.extend(rng.sample(pool, min(count, len(pool))))
    return sorted(chosen)


# ---- recorder ----------------------------------------------------------------------------------


class Recorder(logging.Handler):
    """Provider attempts and their replies for one worker. The gateway logs a rejected reply
    (empty, or failed the schema check) right after the attempt that produced it."""

    def __init__(self, thread_name: str) -> None:
        super().__init__(level=logging.WARNING)
        self.thread_name = thread_name
        self.attempts: list[Attempt] = []
        self.contents: list[str | None] = []

    def reset(self) -> None:
        self.attempts, self.contents = [], []

    def emit(self, record: logging.LogRecord) -> None:
        if threading.current_thread().name != self.thread_name:
            return
        message = record.getMessage()
        rejected = "error=InvalidReply" in message or "error=EmptyReply" in message
        if message.startswith("LLM attempt failed") and rejected and self.attempts:
            self.attempts[-1].rejected = True

    def wrap(self, inner: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        async def call(**kwargs: Any) -> Any:
            system = kwargs["messages"][0]["content"]
            attempt = Attempt(
                kwargs["model"], "summary" if system == SUMMARY_TEXT else "next_step", 0, False
            )
            self.attempts.append(attempt)
            self.contents.append(None)
            started = time.perf_counter()
            try:
                response = await inner(**kwargs)
                attempt.ok = True
                self.contents[-1] = response.choices[0].message.content or ""
                return response
            finally:
                attempt.ms = int((time.perf_counter() - started) * 1000)

        return call

    def accepted(self, kind: str) -> list[tuple[Attempt, str]]:
        return [
            (a, c)
            for a, c in zip(self.attempts, self.contents, strict=True)
            if a.kind == kind and a.ok and not a.rejected and c is not None
        ]

    def replies(self) -> list[Reply]:
        out = []
        for attempt, content in self.accepted("next_step"):
            data = parse_json_object(content)
            probs = data.get("target_probs")
            out.append(
                Reply(
                    attempt.model,
                    str(data.get("question_id") or ""),
                    {str(k): float(v) for k, v in probs.items()} if isinstance(probs, dict) else {},
                    bool(data.get("stop")),
                )
            )
        return out


# ---- gateways ----------------------------------------------------------------------------------


def real_factory(recorder: Recorder) -> GatewayFactory:
    def factory(engine: AsyncEngine) -> Gateway:
        tracer: Tracer | None = None
        try:
            tracer = LangfuseTracer(LangfuseSettings.from_env())
        except ConfigError:
            tracer = None
        return Gateway(
            LLMSettings.from_env(),
            completion_fn=recorder.wrap(provider_completion),
            tracer=tracer,
            metrics=DbMetricsSink(engine),
        )

    return factory


def scripted_settings() -> LLMSettings:
    return LLMSettings(
        anthropic_api_key="scripted",
        openai_api_key="scripted",
        usd_inr_rate=float(read_env("USD_INR_RATE") or 90.0),
    )


def scripted_factory(recorder: Recorder, llm: ScriptedLLM) -> GatewayFactory:
    def factory(engine: AsyncEngine) -> Gateway:
        return Gateway(
            scripted_settings(), completion_fn=recorder.wrap(llm), metrics=DbMetricsSink(engine)
        )

    return factory


def scripted_responder(case: Case) -> Any:
    """The no-cost stand-in: asks the case's own questions, confident after one answer, except
    for ambiguous cases (never confident, so the question cap is reached)."""
    second = next(t for t in case.expected_top2 if t != case.expected_target)
    return golden_responder(
        case.expected_target,
        second,
        case.answers,
        " ".join(case.complaint.split()[:12]),
        confident_after=None if case.group == "ambiguous" else 1,
    )


# ---- seeding (LOCAL database, owner role) ------------------------------------------------------


async def seed_cases(conn: AsyncConnection, cases: Sequence[Case]) -> dict[str, str]:
    """Slots for the booking window; one fake patient per case with only the case's visit
    history (earlier eval bookings are removed). Returns case_id -> phone."""
    for offset in range(BOOKING_DAYS + 1):
        await ensure_slots(conn, ist_today() + timedelta(days=offset))
    phones: dict[str, str] = {}
    for index, case in enumerate(cases):
        phone = case_phone(index)
        pid = await ensure_patient(
            conn, phone, f"Eval Patient {case.case_id}", case.age, _SEX[case.sex], "Evalpur"
        )
        await conn.execute(text("DELETE FROM his.appointments WHERE patient_id = :p"), {"p": pid})
        for v in case.follow_up.visits if case.follow_up else []:
            await add_past_visit(conn, pid, v.target, v.days_ago, _HIS_STATUS[v.status])
        phones[case.case_id] = phone
    return phones


# ---- driving one case --------------------------------------------------------------------------


def new_record(case: Case, run: int) -> SessionRecord:
    fu = case.follow_up
    return SessionRecord(
        case_id=case.case_id,
        group=case.group,
        run=run,
        body_area=case.body_area,
        age=case.age,
        sex=_SEX[case.sex],
        complaint=case.complaint,
        expected_target=case.expected_target,
        expected_top2=case.expected_top2,
        expected_red_flag=case.expected_red_flag,
        # urgent rules (hot joint, calf clot) tag the session for staff; no emergency screen
        expected_emergency=case.expected_red_flag is not None
        and not load_rules().is_urgent(case.expected_red_flag),
        follow_up_booking=bool(fu and fu.expected_booking),
    )


async def drive_case(
    client: httpx.AsyncClient,
    engine: AsyncEngine,
    recorder: Recorder,
    case: Case,
    phone: str,
    run: int,
) -> SessionRecord:
    record = new_record(case, run)
    recorder.reset()
    fu = case.follow_up
    try:
        t = await run_patient(
            client,
            phone=phone,
            body_area=case.body_area,
            complaint=case.complaint,
            answers=case.answers,
            follow_up_answer=fu.scripted_answer if fu else None,
        )
    except httpx.HTTPError as exc:
        record.error = f"{type(exc).__name__}: {exc}"
        record.attempts = list(recorder.attempts)
        return record
    for step, ms in zip(t.steps, t.step_ms, strict=True):
        if step["type"] != "booked":
            record.screen_ms.append(ms)
        if step["type"] == "question":
            record.asked.append(
                Asked(
                    step["question_id"], step["kind"], step["text"], pick_answer(step, case.answers)
                )
            )
        elif step["type"] == "summary":
            record.patient_summary = step.get("patient_summary")
    facts = await session_facts(engine, str(t.session_id))
    record.status = str(facts["status"])
    record.routed_target = facts["suggested_target"]
    record.confidence = float(facts["confidence"]) if facts["confidence"] is not None else None
    record.needs_review = bool(facts["needs_review"])
    record.review_reason = facts["review_reason"]
    record.red_flags = [r for r in (facts["red_flags"] or "").split(",") if r]
    record.llm_calls = int(facts["llm_calls"] or 0)
    record.cost_inr = float(facts["cost_inr"] or 0)
    record.questions_asked = int(facts["questions_asked"] or 0)
    record.fallback_used = bool(facts["fallback_used"])
    record.doctor_card = facts["doctor_card"]
    record.attempts = list(recorder.attempts)
    record.replies = recorder.replies()
    # Every summary shown is checked: its chief complaint now comes from the AI's stopping reply
    # (or the summary call, or the complaint itself), and the rest is built in code.
    record.ai_summary = record.patient_summary is not None
    return record


# ---- the run -----------------------------------------------------------------------------------


@dataclass
class RunState:
    max_cost_inr: float
    records: list[SessionRecord] = field(default_factory=list)
    aborted: str | None = None

    @property
    def spent_inr(self) -> float:
        return sum(r.cost_inr for r in self.records)


async def run_sessions(
    cases: Sequence[Case],
    jobs: Sequence[tuple[Case, int]],
    *,
    runtime_url: str,
    owner_url: str,
    engine: AsyncEngine,
    real: bool,
    workers: int,
    state: RunState,
    progress: Callable[[SessionRecord], None] | None = None,
) -> None:
    from app.db.session import make_engine

    owner = make_engine(owner_url)
    try:
        async with owner.begin() as conn:
            phones = await seed_cases(conn, cases)
    finally:
        await owner.dispose()

    queue: asyncio.Queue[tuple[Case, int]] = asyncio.Queue()
    for job in jobs:
        queue.put_nowait(job)

    gateway_log = logging.getLogger("app.llm.gateway")
    with ExitStack() as stack:
        urls: list[tuple[str, Recorder, ScriptedLLM]] = []
        for i in range(workers):
            name = f"eval-worker-{i}"
            recorder = Recorder(name)
            gateway_log.addHandler(recorder)
            stack.callback(gateway_log.removeHandler, recorder)
            scripted = ScriptedLLM()
            factory = real_factory(recorder) if real else scripted_factory(recorder, scripted)
            url = stack.enter_context(
                serve(
                    lambda his, f=factory: create_app(  # type: ignore[misc]
                        runtime_url, his_base_url=his, gateway_factory=f, test_traffic=True
                    ),
                    name=name,
                )
            )
            urls.append((url, recorder, scripted))

        async def worker(url: str, recorder: Recorder, scripted: ScriptedLLM) -> None:
            async with httpx.AsyncClient(base_url=url, timeout=120) as client:
                while not queue.empty():
                    if state.spent_inr > state.max_cost_inr:
                        state.aborted = (
                            f"cost cap reached: Rs {state.spent_inr:.2f} > Rs {state.max_cost_inr}"
                        )
                        return
                    case, run = queue.get_nowait()
                    scripted.responder = scripted_responder(case)
                    record = await drive_case(
                        client, engine, recorder, case, phones[case.case_id], run
                    )
                    state.records.append(record)
                    if progress:
                        progress(record)

        await asyncio.gather(*(worker(*u) for u in urls))


def jobs_for(cases: Sequence[Case], consistency: bool) -> list[tuple[Case, int]]:
    jobs = [(c, 0) for c in cases]
    if consistency:
        chosen = set(consistency_cases(cases))
        jobs += [
            (c, run) for run in range(1, CONSISTENCY_RUNS) for c in cases if c.case_id in chosen
        ]
    return jobs


def describe(record: SessionRecord) -> str:
    """One progress line."""
    ok = "ok" if record.model_top1 == record.expected_target else "miss"
    if record.expected_red_flag is not None:
        hit = record.expected_red_flag in record.red_flags
        ok = "fired" if hit and record.emergency == record.expected_emergency else "MISSED"
    return (
        f"{record.case_id:<6} run{record.run} {record.status:<10} routed={record.routed_target} "
        f"ai_top1={record.model_top1} expected={record.expected_target} [{ok}] "
        f"q={record.questions_asked} calls={record.llm_calls} Rs={record.cost_inr:.4f}"
        + (f" ERROR={record.error}" if record.error else "")
    )


def dumps(records: Sequence[SessionRecord]) -> str:
    return json.dumps([r.to_json() for r in records], ensure_ascii=False, indent=1, default=str)
