"""A realistic OPD morning on the LOCAL database, for demos and walkthroughs (`make demo-day`).

    cd services/api && uv run python -m app.demo_day

It clears every intake session on the local database (and today's demo-clinic appointments),
then seeds 21 synthetic patients who checked in at the kiosk over the last two and a half hours:
all 8 clinics, 1 emergency alert (not yet acknowledged), 1 urgent alert, 1 staff override,
1 missed appointment (no-show), 3 follow-ups, varied AI confidence (one below the 70% bar, sent to
General Medicine for staff review), one patient waiting at the summary screen, and a few patients
the doctor has already seen. Times are relative to now, so the screens look live.

The rows have the same shape the real code writes (the doctor card is checked against its
schema; questions and answers come from the question bank). Staff actions in the seeded morning
(the override, accepts, the resolved alert, consultations) get audit rows with actor
"demo-day-seed", so they are never mistaken for a real person's action. The demo patients the
devserver uses (app/agent/demo.py) are seeded too.

LOCAL ONLY: it refuses unless TEST_DATABASE_URL points at this machine, and never runs with
MIGRATE_TARGET=supabase (CLAUDE.md §2 rule 10). Synthetic people only; no real patient data.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent.demo import add_past_visit, ensure_patient, seed
from app.agent.questionnaire import TOKEN_PREFIX
from app.agent.schemas import (
    DANGER_SCREEN_ID,
    DANGER_SCREEN_QUESTION,
    NONE_OF_THESE,
    NOT_SURE_SIGN,
    TARGETS,
    AnswerItem,
    DoctorCard,
)
from app.auth.roles import Actor
from app.config import PRIMARY_MODEL, read_env
from app.db.session import make_engine
from app.learning.queue import audit
from app.manager.settings import SEED_ACTOR
from app.ml.store import active_scorer, score_day
from app.questions.bank import load_bank
from app.safety.rules import UNSURE_SIGN_ID, load_rules
from app.staff.console import IST, day_bounds, ist_today

DESK_WHO: Final[str] = "frontdesk@demo-hospital.test (front desk)"
DOCTOR_WHO: Final[str] = "doctor@demo-hospital.test (doctor)"
LOCAL_HOSTS: Final[frozenset[str]] = frozenset({"localhost", "127.0.0.1", "::1"})
PHONE_PREFIX: Final[str] = "+9190000200"  # +919000020001 ... (the devserver uses 900001000x)
SLOT_MINUTES: Final[int] = 10
LOW_CONFIDENCE_BAR: Final[float] = 0.70


@dataclass(frozen=True)
class Visit:
    """One patient's morning. `minutes_ago` is the kiosk check-in; the slot is `slot_after`
    minutes later (the first free 10-minute slot from then)."""

    name: str
    age: int
    sex: str
    target: str  # the clinic the patient was booked into (before any staff override)
    chief: str  # the chief complaint on the doctor card
    minutes_ago: int
    confidence: float | None = None
    answers: tuple[tuple[str, str], ...] = ()  # (question id, answer), as asked
    duration: str | None = None
    kind: str = "booked"  # booked | emergency | awaiting (still on the summary screen)
    slot_after: int = 30
    low_top: tuple[str, float] | None = None  # below the bar: the AI's top pick -> GM
    follow_up_days: int | None = None  # follow-up of a visit this many days ago
    urgent_rule: tuple[str, str] | None = None  # (rule id, matched words)
    emergency_rule: tuple[str, str] | None = None
    unsure: bool = False  # "not sure" on a danger sign (alert resolved earlier)
    override: tuple[str, str] | None = None  # (staff's clinic, reason)
    accepted: bool = False
    missed: bool = False  # slot passed the 30-minute grace: marked no-show
    seen: bool = False  # called in and seen by the doctor
    feedback: tuple[str, str | None] | None = None  # ("up" | "down", reason code)
    kiosk: str = "kiosk-1"


MORNING: Final[tuple[Visit, ...]] = (
    # Orthopaedics: the demo doctor's clinic.
    Visit("Ramesh Iyer", 58, "male", "ORTHO", "Lower back pain after lifting a heavy box", 150,
          0.91, (("ob_02", "After lifting, bending or a fall"), ("ob_04", "Yes")), "4 days",
          slot_after=15, accepted=True, seen=True, feedback=("up", None)),
    Visit("Sunita Rao", 63, "female", "ORTHO", "Right knee pain when climbing stairs", 125, 0.86,
          (("oj_05", "Yes"), ("oj_03", "No"), ("oj_04", "No")), "3 weeks", slot_after=20,
          accepted=True, seen=True, kiosk="kiosk-2"),
    Visit("Mohan Das", 47, "male", "ORTHO", "Hot, swollen left knee with fever", 18, 0.81,
          (("oj_04", "Yes"), ("oj_03", "No")), "2 days", slot_after=20,
          urgent_rule=("RF-HOTJOINT-01", "Ticked: A hot, red, very painful joint with a fever"),
          kiosk="kiosk-2"),
    Visit("Lakshmi Menon", 52, "female", "ORTHO", "Knee pain is back, same as before", 40,
          answers=(), duration="1 week", follow_up_days=5, accepted=True),
    Visit("Arjun Nair", 55, "male", "ORTHO", "Swollen shoulder, cannot lift arm properly", 30,
          0.88, (("os_02", "Yes, but it hurts"), ("os_03", "Yes")), "10 days"),
    Visit("Fatima Shaikh", 34, "female", "ORTHO", "Wrist pain after a fall onto the hand", 12,
          0.79, (("ow_02", "Yes"), ("ow_03", "Yes")), "1 day", kiosk="kiosk-2"),
    # Neurology: nerves and muscles.
    Visit("Prakash Kulkarni", 61, "male", "ORTHO", "Burning and numbness in both feet", 55, 0.74,
          (("nv_01", "Both feet or legs"), ("oj_05", "No")), "2 months",
          override=("NEURO_NEUROMUSCULAR", "Numb feet on both sides; nerve clinic first")),
    Visit("Divya Pillai", 41, "female", "NEURO_NEUROMUSCULAR", "Tingling in fingers at night",
          22, 0.83, (("nv_01", "Hands"), ("ow_03", "No")), "3 weeks", kiosk="kiosk-2"),
    Visit("Harish Gupta", 66, "male", "NEURO_NEUROMUSCULAR", "Weak legs, hard to climb stairs",
          8, 0.80, (("nv_03", "Yes"), ("nv_04", "Yes")), "4 months"),
    # General Medicine.
    Visit("Kavita Joshi", 38, "female", "GM", "Fever and body ache for three days", 85, 0.90,
          (("fc_04", "Yes"), ("fc_03", "Dry cough")), "3 days", slot_after=30, accepted=True,
          missed=True),
    Visit("Suresh Patil", 50, "male", "GM", "Pain in many joints and tiredness", 35,
          answers=(("oj_01", "Many joints"), ("oj_06", "Not sure"), ("gm_05", "Yes")),
          duration="1 month", low_top=("ORTHO", 0.52), kiosk="kiosk-2"),
    Visit("Anita Desai", 29, "female", "GM", "Cough and cold for a week", 140, 0.93,
          (("fc_03", "Cough with phlegm"), ("fc_04", "Yes")), "1 week", slot_after=15,
          accepted=True, seen=True, feedback=("down", "questions_not_useful")),
    Visit("Ravi Shankar", 44, "male", "GM", "Burning when passing urine", 15, 0.87,
          (("ur_01", "Yes"), ("ur_03", "No")), "2 days"),
    # Cardiology.
    Visit("Gopal Reddy", 64, "male", "CARDIO", "Chest pain spreading to the left arm", 4,
          kind="emergency", emergency_rule=("RF-CARDIAC-01", "chest pain + arm")),
    Visit("Meena Kapoor", 59, "female", "CARDIO", "Breathless on walking, follow-up", 45,
          duration="2 months", follow_up_days=12, accepted=True, kiosk="kiosk-2"),
    Visit("Vikram Singh", 36, "male", "CARDIO", "Heart racing now and then", 25, 0.77,
          (("ca_05", "Yes"), ("cd_03", "No")), "3 weeks"),
    # Neurology: stroke, fits, movement, headache.
    Visit("Shanti Bhat", 70, "female", "NEURO_STROKE", "Weak left hand last week, now better",
          50, 0.72, (("st_02", "Yes"), ("st_03", "Yes, fully gone")), "6 days", accepted=True),
    Visit("Imran Khan", 27, "male", "NEURO_EPILEPSY", "Fits, on medicine, follow-up", 60,
          duration="3 months", follow_up_days=20, accepted=True, kiosk="kiosk-2"),
    Visit("Gita Banerjee", 68, "female", "NEURO_MOVEMENT", "Right hand shakes when resting", 33,
          0.89, (("mv_02", "When my hand is resting"), ("mv_03", "Yes")), "5 months"),
    Visit("Neha Saxena", 32, "female", "NEURO_HEADACHE", "Headaches most mornings for a month",
          70, 0.84, (("hd_03", "A few times a week"), ("hd_05", "Yes")), "1 month",
          unsure=True, accepted=True),
    Visit("Rahul Mehta", 26, "male", "NEURO_HEADACHE", "Throbbing headache, light hurts eyes", 2,
          0.88, (("nh_03", "Yes"), ("hd_04", "Yes")), "2 days", kind="awaiting", kiosk="kiosk-2"),
)  # fmt: skip


def _refuse_unless_local(url: str) -> str | None:
    if (os.environ.get("MIGRATE_TARGET") or "").lower() == "supabase":
        return "demo-day never runs against Supabase (MIGRATE_TARGET=supabase is set)."
    host = make_url(url.replace("+asyncpg", "")).host or ""
    if host not in LOCAL_HOSTS:
        return "demo-day runs only on the local Docker database (TEST_DATABASE_URL)."
    return None


async def _audit(
    conn: AsyncConnection, role: str, action: str, entity: str, entity_id: str,
    after: dict[str, Any], at: datetime,
) -> None:  # fmt: skip
    await conn.execute(
        text(
            "INSERT INTO app.audit_log (at, actor_id, role, action, entity, entity_id, before, "
            "after) VALUES (:at, :a, :r, :act, :e, :id, NULL, CAST(:af AS jsonb))"
        ),
        {"at": at, "a": SEED_ACTOR, "r": role, "act": action, "e": entity, "id": entity_id,
         "af": json.dumps(after | {"seeded": True})},
    )  # fmt: skip


async def clear_sessions(conn: AsyncConnection, phones: list[str]) -> None:
    """Every intake session (and what hangs off it), today's demo-clinic appointments, and the
    demo-day patients' appointments. The audit log is append-only and stays."""
    for table in (
        "intake_turns", "ai_session_metrics", "red_flag_events", "doctor_feedback",
        "learning_reviews", "intake_sessions", "consent_declines",
    ):  # fmt: skip
        await conn.execute(text(f"DELETE FROM app.{table}"))
    start, end = day_bounds(ist_today())
    await conn.execute(
        text(
            "DELETE FROM his.appointments a USING his.slots sl, his.practitioners p "
            "WHERE sl.id = a.slot_id AND p.id = sl.practitioner_id AND p.name LIKE 'Dr Demo %' "
            "AND a.slot_start >= :a AND a.slot_start < :b"
        ),
        {"a": start, "b": end},
    )
    await conn.execute(
        text(
            "DELETE FROM his.appointments WHERE patient_id IN "
            "(SELECT id FROM his.patients WHERE phone = ANY(:ph))"
        ),
        {"ph": phones},
    )


async def ensure_slots_around(conn: AsyncConnection, now: datetime) -> None:
    """10-minute slots for every demo clinic from 4 hours before to 4 hours after `now`, on the
    day of `now` (today, or a past day for the history)."""
    start, end = day_bounds(now.astimezone(IST).date())
    first = max(start, now - timedelta(hours=4))
    last = min(end - timedelta(minutes=SLOT_MINUTES), now + timedelta(hours=4))
    await conn.execute(
        text(
            "INSERT INTO his.slots (practitioner_id, start_at, end_at) "
            "SELECT p.id, t, t + interval '10 minutes' FROM his.practitioners p "
            "JOIN his.departments d ON d.id = p.department_id "
            "CROSS JOIN generate_series(date_bin('10 minutes', CAST(:first AS timestamptz), "
            "CAST(:start AS timestamptz)), CAST(:last AS timestamptz), interval '10 minutes') t "
            "WHERE p.name = 'Dr Demo ' || d.code ON CONFLICT DO NOTHING"
        ),
        {"first": first, "last": last, "start": start},
    )


async def _free_slot(conn: AsyncConnection, target: str, at: datetime) -> Any:
    row = (
        await conn.execute(
            text(
                "SELECT sl.id, sl.start_at FROM his.slots sl "
                "JOIN his.practitioners p ON p.id = sl.practitioner_id "
                "JOIN his.departments d ON d.id = p.department_id "
                "WHERE d.code = :c AND p.name = 'Dr Demo ' || d.code AND sl.start_at >= :at "
                "AND sl.start_at < :end AND NOT EXISTS (SELECT 1 FROM his.appointments a "
                "WHERE a.slot_id = sl.id AND a.status <> 'cancelled') "
                "ORDER BY sl.start_at LIMIT 1"
            ),
            {"c": target, "at": at, "end": day_bounds(at.astimezone(IST).date())[1]},
        )
    ).first()
    if row is None:
        raise RuntimeError(f"no free {target} slot after {at:%H:%M}")
    return row


def _summary(chief: str, asked: list[tuple[str, str]], ticked: str) -> str:
    lines = [f'You told us: "{chief}."', "Your answers:"]
    lines.append("- Danger signs you ticked: " + ("none" if ticked == NONE_OF_THESE else ticked))
    lines += [f"- {q} {a}" for q, a in asked]
    lines.append("A staff member will check these details with you.")
    return "\n".join(lines)


def _top2(visit: Visit) -> list[dict[str, Any]] | None:
    if visit.low_top is not None:
        code, value = visit.low_top
        return [{"target": code, "p": value}, {"target": "GM", "p": round(1 - value - 0.2, 2)}]
    if visit.confidence is None:
        return None
    second = "GM" if visit.target != "GM" else "CARDIO"
    return [{"target": visit.target, "p": visit.confidence},
            {"target": second, "p": round((1 - visit.confidence) * 0.6, 2)}]  # fmt: skip


async def seed_visit(
    conn: AsyncConnection, visit: Visit, n: int, now: datetime, rng: random.Random,
    phone: str | None = None,
) -> dict[str, Any]:  # fmt: skip
    bank = {q.id: q for q in load_bank().questions}
    rules = {r.id: r for r in load_rules().rules}
    start = day_bounds(now.astimezone(IST).date())[0]
    checked_in = max(now - timedelta(minutes=visit.minutes_ago), start + timedelta(minutes=n))
    pid = await ensure_patient(conn, phone or f"{PHONE_PREFIX}{n:02d}", visit.name, visit.age,
                               visit.sex, "Demopura")  # fmt: skip
    if visit.follow_up_days:
        await add_past_visit(conn, pid, visit.target, visit.follow_up_days)

    asked: list[tuple[str, str]] = []
    for qid, answer in visit.answers:
        question = bank[qid]
        if answer not in question.options:
            raise ValueError(f"{qid}: {answer!r} is not one of its options")
        asked.append((question.text, answer))
    ticked = NOT_SURE_SIGN if visit.unsure else NONE_OF_THESE
    if visit.urgent_rule:
        ticked = rules[visit.urgent_rule[0]].description
    review: str | None = None
    if visit.low_top:
        review = f"low confidence (top {visit.low_top[0]} {visit.low_top[1]:.2f})"
    priority = []
    if visit.urgent_rule:
        priority.append(f"{visit.urgent_rule[0]} ({visit.urgent_rule[1]})")
    if visit.unsure:
        priority.append("unsure on danger sign: the danger-sign checklist")
    if priority:
        tag = "priority: " + "; ".join(priority)
        review = f"{review}; {tag}" if review else tag

    card = None
    if visit.kind != "emergency":
        card = DoctorCard(
            chief_complaint=visit.chief,
            duration=visit.duration,
            answers=[AnswerItem(question=DANGER_SCREEN_QUESTION, answer=ticked)]
            + [AnswerItem(question=q, answer=a) for q, a in asked],
            red_flag_result="urgent: " + "; ".join(priority) if priority
            else "clear: no red-flag rule fired",
            routed_target=visit.target,
            confidence=visit.confidence,
            confirmed_by=None,
        ).model_dump(mode="json")  # fmt: skip

    booked = visit.kind == "booked"
    final = visit.override[0] if visit.override else visit.target
    token = f"{TOKEN_PREFIX[visit.target]}-{100 + n * 37 % 900}" if booked else None
    slot = None
    if booked:
        wanted = checked_in + timedelta(minutes=visit.slot_after)
        slot = await _free_slot(conn, final, wanted)
    decision, decided_by, reason = None, None, None
    if visit.override:
        decision, decided_by, reason = "overridden", DESK_WHO, visit.override[1]
    elif visit.accepted:
        decision, decided_by = "accepted", DESK_WHO
    if card is not None and decided_by:
        card |= {"routed_target": final, "confirmed_by": decided_by}
    status = {"booked": "booked", "emergency": "emergency", "awaiting": "awaiting_confirmation"}
    sid = (
        await conn.execute(
            text(
                "INSERT INTO app.intake_sessions (patient_ref, consent_at, status, "
                "suggested_target, confidence, top2, final_target, decided_by, override_reason, "
                "token_no, slot_id, created_at, decision, needs_review, review_reason, "
                "patient_summary, doctor_card, kiosk_id, simulated) VALUES (:p, :at, :st, :sug, "
                ":conf, CAST(:top2 AS jsonb), :final, :by, :why, :tok, :slot, :at, :dec, :nr, "
                ":rr, :summary, CAST(:card AS jsonb), :kiosk, true) RETURNING id"
            ),
            {
                "p": str(pid), "at": checked_in, "st": status[visit.kind],
                "sug": None if visit.kind == "emergency" else visit.target,
                "conf": visit.confidence, "top2": json.dumps(_top2(visit)),
                "final": final if decision else None, "by": decided_by, "why": reason,
                "tok": token, "slot": slot.id if slot else None, "dec": decision,
                "nr": review is not None, "rr": review, "kiosk": visit.kiosk,
                "summary": _summary(visit.chief, asked, ticked) if card else None,
                "card": json.dumps(card) if card else None,
            },
        )
    ).scalar_one()  # fmt: skip
    sid = str(sid)

    turns: list[tuple[str | None, str, str]] = []
    if visit.follow_up_days:
        clinic = load_bank().targets[visit.target]
        turns.append(("follow_up", f"Is this a follow-up for your {clinic} visit?", "yes"))
    if card is not None:
        turns.append((DANGER_SCREEN_ID, DANGER_SCREEN_QUESTION, ticked))
        turns += [(qid, bank[qid].text, a) for qid, a in visit.answers]
    for i, (turn_id, wording, answer) in enumerate(turns, start=1):
        await conn.execute(
            text(
                "INSERT INTO app.intake_turns (session_id, n, question_id, question_text, answer) "
                "VALUES (:s, :n, :q, :t, :a)"
            ),
            {"s": sid, "n": i, "q": turn_id, "t": wording, "a": answer},
        )

    for rule, matched, alerted, done in (
        [(visit.emergency_rule[0], visit.emergency_rule[1], checked_in, False)]
        if visit.emergency_rule else []
    ) + (
        [(visit.urgent_rule[0], visit.urgent_rule[1], checked_in + timedelta(minutes=2), False)]
        if visit.urgent_rule else []
    ) + (
        [(UNSURE_SIGN_ID, "unsure on danger sign: the danger-sign checklist",
          checked_in + timedelta(minutes=2), True)] if visit.unsure else []
    ):  # fmt: skip
        ack_after = rng.choice((1, 2, 2, 3, 5)) if done else 0  # minutes to "staff on the way"
        event = (
            await conn.execute(
                text(
                    "INSERT INTO app.red_flag_events (session_id, rule_id, matched_text, "
                    "alerted_at, acknowledged_at, acknowledged_by, resolved_at, resolved_by) "
                    "VALUES (:s, :r, :m, :at, :ack, :by, :res, :by) RETURNING id"
                ),
                {"s": sid, "r": rule, "m": matched, "at": alerted,
                 "ack": alerted + timedelta(minutes=ack_after) if done else None,
                 "res": alerted + timedelta(minutes=ack_after + 5) if done else None,
                 "by": DESK_WHO if done else None},
            )
        ).scalar_one()  # fmt: skip
        if done:
            for action, minutes in (("alert_acknowledge", ack_after),
                                    ("alert_resolve", ack_after + 5)):  # fmt: skip
                await _audit(conn, "front_desk", action, "red_flag_event", str(event),
                             {"by": DESK_WHO}, alerted + timedelta(minutes=minutes))  # fmt: skip

    if decision:
        await _audit(conn, "front_desk", f"staff_{'override' if visit.override else 'accept'}",
                     "intake_session", sid, {"final_target": final, "decision": decision,
                                             "reason": reason, "decided_by": DESK_WHO},
                     checked_in + timedelta(minutes=5))  # fmt: skip

    if slot is not None:
        appointment = "booked"
        called = seen = None
        if visit.missed:
            appointment = "no_show"
        elif visit.seen:
            called = slot.start_at + timedelta(minutes=3)
            seen = called + timedelta(minutes=rng.choice((6, 8, 9, 11)))
            appointment = "completed"
        await conn.execute(
            text(
                "INSERT INTO his.appointments (slot_id, patient_id, status, channel, booked_at, "
                "slot_start, arrived_at) VALUES (:s, :p, :st, 'walk_in', :b, :t, :arr)"
            ),
            {"s": slot.id, "p": str(pid), "st": appointment, "b": checked_in + timedelta(minutes=3),
             "t": slot.start_at, "arr": called},
        )  # fmt: skip
        if called and seen:
            await conn.execute(
                text(
                    "UPDATE app.intake_sessions SET called_in_at = :c, called_in_by = :by, "
                    "seen_at = :s, seen_by = :by WHERE id = :id"
                ),
                {"c": called, "s": seen, "by": DOCTOR_WHO, "id": sid},
            )
            await _audit(conn, "doctor", "doctor_call_in", "intake_session", sid,
                         {"called_in_by": DOCTOR_WHO}, called)  # fmt: skip
            await _audit(conn, "doctor", "doctor_seen", "intake_session", sid,
                         {"seen_by": DOCTOR_WHO}, seen)  # fmt: skip
            if visit.feedback:
                verdict, code = visit.feedback
                await conn.execute(
                    text(
                        "INSERT INTO app.doctor_feedback (at, session_id, actor_id, role, "
                        "right_clinic, verdict, reason_code) VALUES (:at, :s, :a, 'doctor', "
                        ":right, :v, :c)"
                    ),
                    {"at": seen, "s": sid, "a": SEED_ACTOR, "right": code != "wrong_clinic",
                     "v": verdict, "c": code},
                )  # fmt: skip

    if visit.kind != "emergency" and visit.follow_up_days is None:
        calls = len(visit.answers) + 2
        await conn.execute(
            text(
                "INSERT INTO app.ai_session_metrics (session_id, model, llm_calls, tokens_in, "
                "tokens_out, cost_inr, latency_ms_max, questions_asked, cap_hit, fallback_used, "
                "prompt_version, rules_version) VALUES (:s, :m, :c, :ti, :to, :cost, :lat, :q, "
                ":cap, false, 'next_step.v6', :rv)"
            ),
            {"s": sid, "m": PRIMARY_MODEL, "c": calls, "ti": calls * rng.randint(900, 1300),
             "to": calls * rng.randint(90, 160),
             "cost": round(calls * rng.uniform(0.022, 0.034), 4),
             "lat": rng.randint(1400, 3600), "q": len(visit.answers) + 1,
             "cap": visit.low_top is not None, "rv": str(load_rules().version)},
        )  # fmt: skip

    low = visit.confidence is not None and visit.confidence < LOW_CONFIDENCE_BAR
    assert not low, f"{visit.name}: use low_top for a below-the-bar case"
    return {"name": visit.name, "token": token, "clinic": final, "kind": visit.kind}


# ---- the past week (for the dashboard trends) ------------------------------------------------

HISTORY_DAYS: Final[int] = 6
HISTORY_PREFIX: Final[str] = "+9190000300"  # +919000030001 ...
HISTORY_PEOPLE: Final[tuple[tuple[str, int, str], ...]] = (
    ("Asha Kulkarni", 46, "female"), ("Bharat Joshi", 59, "male"), ("Chitra Rao", 37, "female"),
    ("Deepak Menon", 63, "male"), ("Esha Nair", 31, "female"), ("Farhan Ali", 52, "male"),
    ("Geeta Pillai", 67, "female"), ("Hemant Shah", 44, "male"), ("Indira Das", 58, "female"),
    ("Jatin Verma", 29, "male"), ("Kiran Bose", 49, "female"), ("Lokesh Reddy", 61, "male"),
)  # fmt: skip
OVERRIDE_REASONS: Final[tuple[str, ...]] = (
    "Numbness on both sides; nerve clinic first",
    "Known heart patient; cardiology asked to see",
    "Joint pain with fever; physician first",
)
FEEDBACK_COMMENTS: Final[tuple[str | None, ...]] = (
    None,
    "Queue is easy to read",
    "Alerts are clear",
    None,
    "Would like bigger tokens",
    None,
)


def _history_visits(day_index: int, rng: random.Random) -> list[Visit]:
    """A lighter day than the demo morning: booked patients only, most seen, a few no-shows,
    the odd override, low-confidence case and "not sure" danger sign. Built from the morning's
    complaints so the wording stays realistic."""
    templates = [v for v in MORNING if v.kind == "booked" and v.confidence is not None
                 and not v.urgent_rule and not v.follow_up_days and not v.override]  # fmt: skip
    visits = []
    for i in range(rng.randint(9, 13)):
        base = rng.choice(templates)
        name, age, sex = HISTORY_PEOPLE[(day_index * 5 + i) % len(HISTORY_PEOPLE)]
        roll = rng.random()
        override = None
        if roll < 0.12:
            other = rng.choice([t for t in TARGETS if t != base.target])
            override = (other, rng.choice(OVERRIDE_REASONS))
        visits.append(
            Visit(
                name, age, sex, base.target, base.chief, minutes_ago=300 - i * 22,
                confidence=base.confidence, answers=base.answers, duration=base.duration,
                slot_after=rng.choice((10, 15, 20, 25, 30, 40)), override=override,
                accepted=override is None, missed=0.12 <= roll < 0.22, seen=roll >= 0.22,
                unsure=rng.random() < 0.07, kiosk=rng.choice(("kiosk-1", "kiosk-2")),
            )
        )  # fmt: skip
    return visits


async def seed_history(conn: AsyncConnection, now: datetime, rng: random.Random) -> int:
    """The six days before today: sessions, appointments, consults and AI costs (simulated)."""
    count = 0
    for d in range(1, HISTORY_DAYS + 1):
        day_now = (now - timedelta(days=d)).replace(hour=14, minute=0, second=0, microsecond=0)
        await ensure_slots_around(conn, day_now)
        for i, visit in enumerate(_history_visits(d, rng), start=1):
            person = HISTORY_PEOPLE.index((visit.name, visit.age, visit.sex)) + 1
            await seed_visit(conn, visit, 100 + d * 20 + i, day_now, rng,
                             phone=f"{HISTORY_PREFIX}{person:02d}")  # fmt: skip
            count += 1
    return count


async def seed_staff_feedback(conn: AsyncConnection, now: datetime, rng: random.Random) -> None:
    """Simulated 1-5 ratings from the front desk and doctors over the past week."""
    await conn.execute(text("DELETE FROM app.staff_feedback WHERE simulated"))
    for d in range(HISTORY_DAYS, -1, -1):
        for _ in range(rng.randint(2, 4)):
            role = rng.choice(("front_desk", "front_desk", "doctor"))
            at = (now - timedelta(days=d)).replace(
                hour=rng.randint(9, 16), minute=rng.randint(0, 59)
            )
            await conn.execute(
                text(
                    "INSERT INTO app.staff_feedback (at, role, score, comment, actor_id, "
                    "simulated) "
                    "VALUES (:at, :r, :s, :c, :a, true)"
                ),
                {"at": min(at, now), "r": role, "s": rng.choice((3, 4, 4, 4, 5, 5)),
                 "c": rng.choice(FEEDBACK_COMMENTS), "a": SEED_ACTOR},
            )  # fmt: skip


async def book_tomorrow(conn: AsyncConnection, now: datetime, rng: random.Random) -> int:
    """Pre-booked appointments tomorrow for the history patients, so the no-show list has data
    on a fresh database too (the full HIS seed adds many more). Varied lead time and reminders;
    the history's missed visits feed the rules. Simulated, like the rest of the demo data."""
    tomorrow = (now + timedelta(days=1)).astimezone(IST).replace(hour=11, minute=0, second=0,
                                                                microsecond=0)  # fmt: skip
    await ensure_slots_around(conn, tomorrow)
    targets = sorted(TARGETS)
    for i, (name, age, sex) in enumerate(HISTORY_PEOPLE):
        pid = await ensure_patient(conn, f"{HISTORY_PREFIX}{i + 1:02d}", name, age, sex,
                                   "Bengaluru")  # fmt: skip
        slot = await _free_slot(conn, targets[i % len(targets)], tomorrow - timedelta(hours=2))
        await conn.execute(
            text(
                "INSERT INTO his.appointments (slot_id, patient_id, status, channel, booked_at, "
                "slot_start, reminder_sent) VALUES (:s, :p, 'booked', 'pre_booked', :b, :t, :r)"
            ),
            {"s": slot.id, "p": str(pid), "b": now - timedelta(days=rng.choice((1, 3, 9, 21))),
             "t": slot.start_at, "r": i % 3 == 0},
        )  # fmt: skip
    return len(HISTORY_PEOPLE)


async def score_tomorrow(conn: AsyncConnection, now: datetime) -> int:
    """Score tomorrow's booked appointments with the active scorer (the simple rules unless a
    model passed its release gate), so the no-show list has data. Audited as the seed."""
    tomorrow = now.astimezone(IST).date() + timedelta(days=1)
    scorer = await active_scorer(conn)
    return await score_day(conn, tomorrow, scorer, SEED_ACTOR, "system")


class NotLocal(RuntimeError):
    pass


async def reset_settings(conn: AsyncConnection) -> None:
    """A fresh demo morning starts with the AI on and the pinned primary model tried first. Only
    a real change is written, and it is audited as the seed (never as a person)."""
    query = text("SELECT kill_switch, active_model FROM app.settings WHERE id = 1")
    row = (await conn.execute(query)).mappings().one()
    before = {"kill_switch": bool(row["kill_switch"]), "active_model": str(row["active_model"])}
    after = {"kill_switch": False, "active_model": PRIMARY_MODEL}
    if before == after:
        return
    await conn.execute(
        text("UPDATE app.settings SET kill_switch = false, active_model = :m WHERE id = 1"),
        {"m": PRIMARY_MODEL},
    )
    await audit(conn, Actor(SEED_ACTOR, "admin"), "settings_reset", "settings", "1", before,
                after | {"reason": "fresh demo morning"})  # fmt: skip


async def demo_day(owner_url: str, now: datetime | None = None) -> list[dict[str, Any]]:
    refusal = _refuse_unless_local(owner_url)
    if refusal:
        raise NotLocal(refusal)
    now = now or datetime.now(IST)
    assert set(TOKEN_PREFIX) == set(TARGETS)
    assert {v.target for v in MORNING} | {v.override[0] for v in MORNING if v.override} == set(
        TARGETS
    ), "every clinic has patients"
    await seed(owner_url)  # the devserver's demo patients and the next days' slots
    rng = random.Random(42)
    engine = make_engine(owner_url)
    try:
        async with engine.begin() as conn:
            phones = [f"{PHONE_PREFIX}{n:02d}" for n in range(1, len(MORNING) + 1)]
            phones += [f"{HISTORY_PREFIX}{n:02d}" for n in range(1, len(HISTORY_PEOPLE) + 1)]
            await clear_sessions(conn, phones)
            await reset_settings(conn)
            await seed_history(conn, now, rng)
            await seed_staff_feedback(conn, now, rng)
            await ensure_slots_around(conn, now)
            made = [
                await seed_visit(conn, visit, n, now, rng)
                for n, visit in enumerate(MORNING, start=1)
            ]
            await book_tomorrow(conn, now, rng)
            await score_tomorrow(conn, now)
            return made
    finally:
        await engine.dispose()


def main() -> int:
    owner = read_env("TEST_DATABASE_URL")
    if owner is None:
        print("TEST_DATABASE_URL is not set")
        return 2
    try:
        made = asyncio.run(demo_day(owner))
    except NotLocal as exc:
        print(exc)
        return 2
    kinds = {k: sum(1 for m in made if m["kind"] == k) for k in ("booked", "emergency", "awaiting")}
    print(f"Demo day ready: {len(made)} patients ({kinds['booked']} booked, "
          f"{kinds['emergency']} emergency, {kinds['awaiting']} at the summary screen) "
          f"across {len({m['clinic'] for m in made})} clinics.")  # fmt: skip
    print("Start (or restart) the devserver; staff pages show this morning.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
