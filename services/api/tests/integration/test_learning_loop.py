"""Controlled learning loop (T10b) on the test database: capture, queue, review, improve, panel.

Sessions are created committed (the API needs to see them) and removed afterwards. Audit rows
stay: app.audit_log is append-only.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import random
import re
import uuid
from collections.abc import Iterator, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.session import make_engine
from app.learning import queue
from app.learning.export import approve, export_reviewed
from app.main import create_app
from app.ml import store
from app.ml.features import IST, AppointmentRow
from app.ml.model import RULES_VERSION
from app.ml.train import train_and_register
from app.questions.bank import load_bank

MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "migrations"
    / "versions"
    / ("0010_doctor_feedback_reasons.py")
)
_spec = importlib.util.spec_from_file_location("migration_0010", MIGRATION)
assert _spec is not None and _spec.loader is not None
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)
BANK = load_bank()
Q = next(q for q in BANK.questions if q.id == "ob_01")  # "how long" for back pain
DOCTOR = {"X-Actor-Id": "dr-1", "X-Actor-Role": "doctor"}
MANAGER = {"X-Actor-Id": "mgr-1", "X-Actor-Role": "manager"}
DESK = {"X-Actor-Id": "desk-1", "X-Actor-Role": "front_desk"}
CARD = {"chief_complaint": "back pain", "routed_target": "ORTHO"}


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


async def _exec(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = make_engine(url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params or {})
            return list(result.mappings()) if result.returns_rows else []
    finally:
        await engine.dispose()


async def _session(
    url: str,
    *,
    complaint: str,
    suggested: str,
    confidence: float,
    final: str | None = None,
    override_reason: str | None = None,
    card: bool = True,
    is_test: bool = False,
    answers: Sequence[tuple[str, str]] = (),
    events: Sequence[str] = (),
) -> str:
    phone = f"+916{uuid.uuid4().int % 1_000_000_000:09d}"
    [patient] = await _exec(
        url,
        "INSERT INTO his.patients (phone, name, age, sex, distance_band) "
        "VALUES (:ph, 'Learning Test', 45, 'female', 'near') RETURNING id",
        {"ph": phone},
    )
    [row] = await _exec(
        url,
        "INSERT INTO app.intake_sessions (patient_ref, status, suggested_target, confidence, "
        "top2, final_target, override_reason, doctor_card, is_test) VALUES (:p, 'booked', :s, "
        ":c, CAST(:top2 AS jsonb), :f, :o, CAST(:card AS jsonb), :t) RETURNING id",
        {"p": str(patient["id"]), "s": suggested, "c": confidence, "f": final,
         "o": override_reason, "t": is_test,
         "top2": json.dumps([{"target": suggested, "p": confidence},
                             {"target": "GM", "p": round(1 - confidence, 2)}]),
         "card": json.dumps(CARD) if card else None},
    )  # fmt: skip
    sid = str(row["id"])
    turns = [("complaint", "What brings you in today? (body area: back)", complaint)]
    turns += [(qid, f"Question {qid}", answer) for qid, answer in answers]
    for n, (qid, qtext, answer) in enumerate(turns, start=1):
        await _exec(
            url,
            "INSERT INTO app.intake_turns (session_id, n, question_id, question_text, answer) "
            "VALUES (:s, :n, :q, :qt, :a)",
            {"s": sid, "n": n, "q": qid, "qt": qtext, "a": answer},
        )
    for rule in events:
        await _exec(
            url,
            "INSERT INTO app.red_flag_events (session_id, rule_id, matched_text) "
            "VALUES (:s, :r, 'test')",
            {"s": sid, "r": rule},
        )
    return sid


@pytest.fixture
def sessions(migrated_test_db: str) -> Iterator[dict[str, str]]:
    url = migrated_test_db
    made = {
        "override": _run(_session(url, complaint="My lower back hurts after lifting boxes.",
                                  suggested="ORTHO", confidence=0.82,
                                  final="NEURO_NEUROMUSCULAR",
                                  override_reason="Numbness in both feet",
                                  answers=[(Q.id, Q.options[0])])),
        "low": _run(_session(url, complaint="I feel tired and weak all the time.",
                             suggested="GM", confidence=0.55)),
        "not_sure": _run(_session(url, complaint="My knee hurts when I climb stairs.",
                                  suggested="ORTHO", confidence=0.9,
                                  answers=[("oj_01", "Not sure"), ("oj_02", "Not sure")])),
        "unsure": _run(_session(url, complaint="Headache since this morning.",
                                suggested="NEURO_HEADACHE", confidence=0.9,
                                events=["UNSURE-DANGER-SIGN"])),
        "alarm": _run(_session(url, complaint="Chest feels tight after running.",
                               suggested="CARDIO", confidence=0.9, events=["RF-CHEST-01"])),
        "clean": _run(_session(url, complaint="Cough and cold for one week.",
                               suggested="GM", confidence=0.95)),
        "no_card": _run(_session(url, complaint="Fever since two days.", suggested="GM",
                                 confidence=0.95, card=False)),
        # "Did not check" is a normal answer: one "Not sure" plus one "Did not check" is not 2+.
        "checked": _run(_session(url, complaint="I have had a fever since yesterday.",
                                 suggested="GM", confidence=0.9,
                                 answers=[("fc_01", "Not sure"), ("fc_02", "Did not check")])),
        # Test traffic with signals that would otherwise queue it (low confidence, override).
        "test": _run(_session(url, complaint="My back hurts after a fall.", suggested="ORTHO",
                              confidence=0.4, final="GM", override_reason="test override reason",
                              answers=[("ob_01", "Not sure"), ("ob_02", "Not sure")],
                              events=["UNSURE-DANGER-SIGN"], is_test=True)),
    }  # fmt: skip
    yield made
    ids = list(made.values())
    for table in ("doctor_feedback", "learning_reviews", "red_flag_events", "intake_turns"):
        _run(_exec(url, f"DELETE FROM app.{table} WHERE session_id::text = ANY(:ids)",
                   {"ids": ids}))  # fmt: skip
    patients = _run(_exec(url, "SELECT patient_ref FROM app.intake_sessions WHERE id::text = "
                               "ANY(:ids)", {"ids": ids}))  # fmt: skip
    _run(_exec(url, "DELETE FROM app.intake_sessions WHERE id::text = ANY(:ids)", {"ids": ids}))
    _run(_exec(url, "DELETE FROM his.patients WHERE id::text = ANY(:p)",
               {"p": [p["patient_ref"] for p in patients]}))  # fmt: skip


@pytest.fixture
def client(migrated_test_db: str) -> Iterator[TestClient]:
    with TestClient(create_app(database_url=migrated_test_db, dev_auth=True)) as c:
        yield c


def _reasons(client: TestClient, sid: str, status: str = "pending") -> list[str] | None:
    items = client.get(f"/api/learning/queue?status={status}&limit=200", headers=MANAGER).json()
    for item in items["items"]:
        if item["session_id"] == sid:
            return [r["code"] for r in item["reasons"]]
    return None


def _audit(url: str, action: str, entity_id: str) -> list[Any]:
    rows: list[Any] = _run(_exec(url, "SELECT actor_id, role, before, after FROM app.audit_log "
                           "WHERE action = :a AND entity_id = :e ORDER BY id",
                      {"a": action, "e": entity_id}))  # fmt: skip
    return rows


# ---- 2. the queue: reasons ----


def test_reason_codes_match_the_database_view() -> None:
    in_view = set(re.findall(r"'([a-z_]+)' AS reason|, '([a-z_]+)'", migration.LEARNING_QUEUE_VIEW))
    codes = {a or b for a, b in in_view} - {"pending"}
    assert codes == set(queue.REASONS)


def test_each_signal_puts_the_session_in_the_queue_with_its_reason(
    client: TestClient, sessions: dict[str, str]
) -> None:
    assert _reasons(client, sessions["override"]) == ["staff_override"]
    assert _reasons(client, sessions["low"]) == ["low_confidence"]
    assert _reasons(client, sessions["not_sure"]) == ["not_sure_answers"]
    assert _reasons(client, sessions["unsure"]) == ["unsure_danger_sign"]
    assert _reasons(client, sessions["clean"]) is None  # nothing to learn from
    assert _reasons(client, sessions["alarm"]) is None  # an alert alone is not a false alarm
    assert _reasons(client, sessions["checked"]) is None  # "Did not check" is not uncertainty
    one = client.get("/api/learning/queue?reason=low_confidence&limit=200", headers=MANAGER)
    assert all("low_confidence" in [r["code"] for r in i["reasons"]] for i in one.json()["items"])
    assert client.get("/api/learning/queue?reason=bogus", headers=MANAGER).status_code == 422


def test_the_queue_is_for_reviewers_only(client: TestClient) -> None:
    assert client.get("/api/learning/queue", headers=DESK).status_code == 403
    assert client.get("/api/learning/queue", headers=DOCTOR).status_code == 200


# ---- 1. capture ----


def test_doctor_thumbs_down_enters_the_queue_and_is_audited(
    client: TestClient, sessions: dict[str, str], migrated_test_db: str
) -> None:
    sid = sessions["clean"]
    up = client.post(f"/api/doctor/sessions/{sid}/feedback", json={"thumbs_up": True},
                     headers=DOCTOR)  # fmt: skip
    assert up.status_code == 201 and _reasons(client, sid) is None
    down = client.post(
        f"/api/doctor/sessions/{sid}/feedback",
        json={"thumbs_up": False, "reason_code": "wrong_clinic", "correct_target": "CARDIO",
              "note": "This is a chest problem"},
        headers=DOCTOR,
    )  # fmt: skip
    assert down.status_code == 201
    assert _reasons(client, sid) == ["doctor_thumbs_down"]
    audits = _audit(migrated_test_db, "doctor_feedback", sid)
    assert [a["after"]["verdict"] for a in audits] == ["up", "down"]
    assert audits[-1]["after"]["correct_target"] == "CARDIO"
    assert audits[-1]["actor_id"] == "dr-1" and audits[-1]["role"] == "doctor"


def test_doctor_feedback_rules(
    client: TestClient, sessions: dict[str, str], migrated_test_db: str
) -> None:
    body = {"thumbs_up": False, "reason_code": "other"}
    url = f"/api/doctor/sessions/{sessions['clean']}/feedback"
    assert client.post(url, json=body, headers=DESK).status_code == 403  # doctors only
    with TestClient(create_app(database_url=migrated_test_db)) as plain:
        assert plain.post(url, json=body).status_code == 401  # no sign-in, no dev headers
    no_card = f"/api/doctor/sessions/{sessions['no_card']}/feedback"
    assert client.post(no_card, json=body, headers=DOCTOR).status_code == 409
    missing = f"/api/doctor/sessions/{uuid.uuid4()}/feedback"
    assert client.post(missing, json=body, headers=DOCTOR).status_code == 404
    long = {"thumbs_up": False, "reason_code": "other", "note": "x" * 301}
    assert client.post(url, json=long, headers=DOCTOR).status_code == 422


def test_staff_can_mark_a_red_flag_false_alarm_once(
    client: TestClient, sessions: dict[str, str], migrated_test_db: str
) -> None:
    sid = sessions["alarm"]
    [event] = _run(_exec(migrated_test_db, "SELECT id FROM app.red_flag_events "
                                           "WHERE session_id::text = :s", {"s": sid}))  # fmt: skip
    url = f"/api/staff/red-flag-events/{event['id']}/false-alarm"
    body = {"reason": "Patient was describing a past episode"}
    assert client.post(url, json=body, headers=DESK).status_code == 200
    assert _reasons(client, sid) == ["red_flag_false_alarm"]
    assert client.post(url, json=body, headers=DESK).status_code == 409
    [audit] = _audit(migrated_test_db, "red_flag_false_alarm", str(event["id"]))
    assert audit["before"] == {"false_alarm": False} and audit["after"]["rule_id"] == "RF-CHEST-01"


# ---- 3. human review ----


def test_reviewer_marks_the_correct_clinic_pending_to_reviewed(
    client: TestClient, sessions: dict[str, str], migrated_test_db: str
) -> None:
    sid = sessions["override"]
    body = {"correct_target": "NEURO_NEUROMUSCULAR", "note": "Nerve symptoms; staff were right"}
    assert client.post(f"/api/learning/queue/{sid}/review", json=body,
                       headers=DESK).status_code == 403  # fmt: skip
    bad = {"correct_target": "DERMATOLOGY"}
    assert client.post(f"/api/learning/queue/{sid}/review", json=bad,
                       headers=MANAGER).status_code == 422  # fmt: skip
    done = client.post(f"/api/learning/queue/{sid}/review", json=body, headers=MANAGER)
    assert done.status_code == 200 and done.json()["status"] == "reviewed"
    assert _reasons(client, sid) is None and _reasons(client, sid, "reviewed") == ["staff_override"]
    again = client.post(f"/api/learning/queue/{sid}/review", json=body, headers=DOCTOR)
    assert again.status_code == 409
    [audit] = _audit(migrated_test_db, "learning_review", sid)
    assert audit["before"] == {"status": "pending"}
    assert audit["after"]["correct_target"] == "NEURO_NEUROMUSCULAR"
    assert audit["actor_id"] == "mgr-1"
    outside = client.post(f"/api/learning/queue/{sessions['clean']}/review", json=body,
                          headers=MANAGER)  # fmt: skip
    assert outside.status_code == 404  # not in the queue


# ---- 4. improve: export and approval ----


def test_reviewed_cases_export_as_candidates_and_need_a_named_approval(
    client: TestClient, sessions: dict[str, str], migrated_test_db: str, tmp_path: Path
) -> None:
    sid = sessions["override"]
    client.post(f"/api/learning/queue/{sid}/review", headers=MANAGER,
                json={"correct_target": "NEURO_NEUROMUSCULAR"})  # fmt: skip

    async def go() -> list[dict[str, Any]]:
        engine = make_engine(migrated_test_db)
        try:
            async with engine.connect() as conn:
                tx = await conn.begin()
                try:
                    return await export_reviewed(conn)
                finally:
                    await tx.rollback()  # leave exported_at unset for other runs
        finally:
            await engine.dispose()

    [cand] = [c for c in _run(go()) if c["session_id"] == sid]
    case = cand["case"]
    assert cand["problems"] == [] and cand["queue_reasons"] == ["staff_override"]
    assert case["complaint"] == "My lower back hurts after lifting boxes."
    assert case["body_area"] == "back" and case["sex"] == "F" and case["age"] == 45
    assert case["answers"] == {Q.id: Q.options[0]}
    assert case["expected_target"] == "NEURO_NEUROMUSCULAR"
    assert case["expected_top2"] == ["NEURO_NEUROMUSCULAR", "ORTHO"]

    candidates = tmp_path / "candidates.jsonl"
    bad = dict(cand, candidate_id="C-bad00000", problems=["free-text answer left out"])
    candidates.write_text(json.dumps(cand) + "\n" + json.dumps(bad) + "\n", encoding="utf-8")
    learned = tmp_path / "learned.jsonl"
    with pytest.raises(ValueError, match="must name"):
        approve(candidates, [cand["candidate_id"]], "  ", learned)
    with pytest.raises(ValueError, match="has problems"):
        approve(candidates, ["C-bad00000"], "Dr A", learned)
    assert not learned.exists()  # nothing is added without a clean, named approval
    assert approve(candidates, [cand["candidate_id"]], "Dr A", learned) == ["L-01"]
    [row] = [json.loads(line) for line in learned.read_text().splitlines()]
    assert row["case_id"] == "L-01" and row["provenance"]["approved_by"] == "Dr A"
    assert row["provenance"]["reviewed_by"] == "mgr-1"
    with pytest.raises(ValueError, match="already in the golden set"):
        approve(candidates, [cand["candidate_id"]], "Dr A", learned)


def test_export_redacts_the_complaint_again(migrated_test_db: str) -> None:
    from app.learning.export import build_candidate

    session = {"session_id": str(uuid.uuid4()), "reasons": ["low_confidence"],
               "suggested_target": "GM", "correct_target": "GM", "note": None,
               "reviewed_by": "mgr-1", "top2": None, "age": 30, "sex": "male"}  # fmt: skip
    turns = [{"question_id": "complaint", "question_text": "(body area: general)",
              "answer": "Fever since two days, call me on +91 98765 43210"}]  # fmt: skip
    cand = build_candidate(session, turns, [], BANK, store_rules())
    assert "98765" not in cand["case"]["complaint"]
    assert cand["case"]["group"] == "ambiguous"


def store_rules() -> Any:
    from app.safety.rules import load_rules

    return load_rules()


# ---- 4. improve: no-show retrain must pass the gate before switching ----


def _strong_history(as_of: date, n: int = 6000) -> list[AppointmentRow]:
    """Synthetic history where no-shows clearly follow the inputs: a model can pass the gate."""
    rng = random.Random(7)
    rows = []
    for i in range(n):
        start = datetime(as_of.year, as_of.month, as_of.day, 10, tzinfo=IST) - timedelta(
            days=rng.randint(1, 180)
        )
        reminder, far = rng.random() < 0.6, rng.random() < 0.3
        lead = rng.randint(0, 30)
        z = -3.2 + (0 if reminder else 2.4) + (1.2 if far else 0) + 0.04 * lead
        missed = rng.random() < 1 / (1 + 2.718281828 ** (-z))
        rows.append(AppointmentRow(
            id=f"s{i}", patient_id=f"p{i}", status="no_show" if missed else "completed",
            channel="pre_booked", booked_at=start - timedelta(days=lead), slot_start=start,
            reminder_sent=reminder, age=40, distance_band="far" if far else "near",
        ))  # fmt: skip
    return rows


def test_retrain_switches_only_when_the_gate_passes(migrated_test_db: str) -> None:
    from tests.test_noshow_model import _history

    async def go() -> None:
        engine = make_engine(migrated_test_db)
        try:
            async with engine.connect() as conn:
                tx = await conn.begin()
                try:
                    await conn.execute(text("UPDATE app.noshow_models SET active = false"))
                    weak, on, _ = await train_and_register(conn, _history(), date(2026, 12, 3))
                    assert not weak.gate.passed and on is False  # AUC 0.646 < 0.65
                    assert (await store.active_scorer(conn)).version == RULES_VERSION
                    strong, on, _ = await train_and_register(
                        conn, _strong_history(date(2027, 1, 1)), date(2027, 1, 1)
                    )
                    assert strong.gate.passed and on is True
                    assert (await store.active_scorer(conn)).version == strong.model.version
                finally:
                    await tx.rollback()
        finally:
            await engine.dispose()

    _run(go())


# ---- 6. manager's Learning panel ----


def test_learning_panel_shows_override_rate_reasons_and_queue_size(
    client: TestClient, sessions: dict[str, str]
) -> None:
    assert client.get("/api/manager/learning", headers=DOCTOR).status_code == 403
    panel = client.get("/api/manager/learning", headers=MANAGER).json()
    weeks = panel["override_rate_by_week"]
    assert weeks and weeks[-1]["overridden"] >= 1
    assert all(0 <= w["override_rate"] <= 1 for w in weeks)
    assert any(r["reason"] == "numbness in both feet" for r in panel["top_override_reasons"])
    by_reason = {r["code"]: r["count"] for r in panel["queue_pending_by_reason"]}
    assert set(by_reason) == set(queue.REASONS)
    assert by_reason["staff_override"] >= 1 and by_reason["unsure_danger_sign"] >= 1
    assert panel["queue_pending_total"] >= 4


# ---- test traffic (is_test) ----


def test_test_sessions_never_enter_the_queue_or_the_panel(
    client: TestClient, sessions: dict[str, str]
) -> None:
    assert _reasons(client, sessions["test"]) is None
    assert _reasons(client, sessions["test"], "reviewed") is None
    review = client.post(f"/api/learning/queue/{sessions['test']}/review", headers=MANAGER,
                         json={"correct_target": "ORTHO"})  # fmt: skip
    assert review.status_code == 404
    panel = client.get("/api/manager/learning", headers=MANAGER).json()
    assert all(r["reason"] != "test override reason" for r in panel["top_override_reasons"])


def test_sessions_are_marked_test_only_by_code(migrated_test_db: str) -> None:
    """create_app(test_traffic=True) -> IntakeStore(test_traffic=True) marks new sessions; the
    default (the real kiosk) does not, and the kiosk API has no field to set it."""
    from app.agent.schemas import CheckInExisting, CheckInNew
    from app.agent.store import IntakeStore

    assert "is_test" not in CheckInExisting.model_fields | CheckInNew.model_fields

    async def go() -> dict[bool, bool]:
        engine = make_engine(migrated_test_db)
        out: dict[bool, bool] = {}
        try:
            for flag in (True, False):
                sid = await IntakeStore(engine, test_traffic=flag).create_session("p-x", "h")
                async with engine.begin() as conn:
                    out[flag] = bool(
                        (
                            await conn.execute(
                                text("SELECT is_test FROM app.intake_sessions WHERE id = :s"),
                                {"s": sid},
                            )
                        ).scalar_one()
                    )
                    await conn.execute(
                        text("DELETE FROM app.intake_sessions WHERE id = :s"), {"s": sid}
                    )
        finally:
            await engine.dispose()
        return out

    assert _run(go()) == {True: True, False: False}


def test_mark_test_command_moves_old_sessions_out_and_is_audited(
    client: TestClient, sessions: dict[str, str], migrated_test_db: str
) -> None:
    from app.learning.mark_test import mark_test_sessions

    sid = sessions["low"]
    assert _reasons(client, sid) == ["low_confidence"]

    async def go() -> tuple[int, int, list[str] | None]:
        engine = make_engine(migrated_test_db)
        try:
            async with engine.connect() as conn:
                tx = await conn.begin()
                try:
                    later = datetime.now(IST) + timedelta(minutes=1)
                    counted = await mark_test_sessions(conn, later, "tester", apply=False)
                    marked = await mark_test_sessions(conn, later, "tester", apply=True)
                    rows = await queue.list_queue(conn, session_id=uuid.UUID(sid))
                    audit = (
                        await conn.execute(
                            text(
                                "SELECT after FROM app.audit_log WHERE action = "
                                "'mark_test_sessions' ORDER BY id DESC LIMIT 1"
                            )  # fmt: skip
                        )
                    ).scalar_one()
                    assert audit["sessions"] == marked and audit["is_test"] is True
                    return counted, marked, [r["session_id"] for r in rows] or None
                finally:
                    await tx.rollback()
        finally:
            await engine.dispose()

    counted, marked, still_queued = _run(go())
    assert counted == marked >= 1 and still_queued is None
    with pytest.raises(ValueError, match="time zone"):
        _run(_naive(migrated_test_db))


async def _naive(url: str) -> None:
    from app.learning.mark_test import mark_test_sessions

    engine = make_engine(url)
    try:
        async with engine.connect() as conn:
            await mark_test_sessions(conn, datetime(2026, 12, 4), "tester", apply=False)
    finally:
        await engine.dispose()
