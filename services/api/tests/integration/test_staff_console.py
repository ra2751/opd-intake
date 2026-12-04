"""Front-desk console and doctor view (T12) on the test database, through a live API server
(the HIS is reached over HTTP, as in production, so an override really moves the booking).

Sessions are made committed and removed afterwards. Audit rows stay: app.audit_log is append-only.
"""

from __future__ import annotations

import asyncio
import json
import random
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.agent.demo import ensure_slots, serve
from app.agent.graph import ist_today
from app.agent.schemas import DANGER_SCREEN_QUESTION
from app.db.session import make_engine
from app.main import create_app
from tests.test_auth import token, verifier

pytestmark = [pytest.mark.integration]

DESK = {"X-Actor-Id": "desk-1", "X-Actor-Role": "front_desk"}
DOCTOR = {"X-Actor-Id": "dr-1", "X-Actor-Role": "doctor"}


def doctor(clinic: str) -> dict[str, str]:
    return DOCTOR | {"X-Actor-Clinic": clinic}


MANAGER = {"X-Actor-Id": "mgr-1", "X-Actor-Role": "manager"}
PATIENT_NAME = "Meera Testpatient"
MADE: dict[str, list[str]] = {"sessions": [], "patients": []}


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


async def _exec(url: str, sql: str, params: dict[str, Any] | None = None) -> list[Any]:
    engine = make_engine(url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql), params or {})
            return [dict(r) for r in result.mappings()] if result.returns_rows else []
    finally:
        await engine.dispose()


def _card(target: str, ticked: str = "None of these") -> dict[str, Any]:
    return {
        "chief_complaint": "Knee pain on stairs",
        "duration": "2 weeks",
        "answers": [
            {"question": DANGER_SCREEN_QUESTION, "answer": ticked},
            {"question": "Is it worse on stairs?", "answer": "Yes"},
            {"question": "Did it start after a fall?", "answer": "No"},
        ],
        "red_flag_result": "clear: no red-flag rule fired",
        "routed_target": target,
        "confidence": 0.86,
        "confirmed_by": None,
    }


async def _book(url: str, slot: dict[str, Any], patient: str, status: str) -> str:
    [appt] = await _exec(
        url,
        "INSERT INTO his.appointments (slot_id, patient_id, status, channel, slot_start) "
        "VALUES (:s, :p, :st, 'walk_in', :t) RETURNING id",
        {"s": slot["id"], "p": patient, "st": status, "t": slot["start_at"]},
    )
    return str(appt["id"])


async def _make(
    url: str,
    target: str,
    *,
    status: str = "booked",
    is_test: bool = False,
    events: tuple[str, ...] = (),
    ticked: str = "None of these",
    appointment: str = "booked",
    slot_offset_days: int = 1,
    kiosk: str | None = None,
    review: str | None = None,
    follow_up: bool = False,
) -> dict[str, Any]:
    phone = f"+916{random.randrange(10**8, 10**9)}"
    [patient] = await _exec(
        url,
        "INSERT INTO his.patients (phone, name, age, sex) VALUES (:ph, :n, 52, 'female') "
        "RETURNING id",
        {"ph": phone, "n": PATIENT_NAME},
    )
    MADE["patients"].append(str(patient["id"]))
    slot = None
    if status == "booked":
        day = ist_today() + timedelta(days=slot_offset_days)
        [slot] = await _exec(
            url,
            "SELECT sl.id, sl.start_at FROM his.slots sl "
            "JOIN his.practitioners p ON p.id = sl.practitioner_id "
            "JOIN his.departments d ON d.id = p.department_id "
            "WHERE d.code = :c AND (sl.start_at AT TIME ZONE 'Asia/Kolkata')::date = :day "
            "AND NOT EXISTS (SELECT 1 FROM his.appointments a WHERE a.slot_id = sl.id "
            "AND a.status <> 'cancelled') ORDER BY sl.start_at LIMIT 1",
            {"c": target, "day": day},
        )
    token_no = f"T{random.randrange(10**4, 10**5)}"
    [row] = await _exec(
        url,
        "INSERT INTO app.intake_sessions (patient_ref, status, suggested_target, confidence, "
        "token_no, slot_id, doctor_card, is_test, kiosk_id, needs_review, review_reason) "
        "VALUES (:p, :st, :t, :conf, :tok, :slot, CAST(:card AS jsonb), :test, :k, :nr, :rr) "
        "RETURNING id",
        {"p": str(patient["id"]), "st": status, "t": target, "tok": token_no,
         "slot": slot["id"] if slot else None, "test": is_test, "k": kiosk,
         "conf": None if follow_up or (review or "").startswith("low") else 0.86,
         "nr": review is not None, "rr": review,
         "card": json.dumps(_card(target, ticked)) if status == "booked" else None},
    )  # fmt: skip
    sid = str(row["id"])
    MADE["sessions"].append(sid)
    if follow_up:
        await _exec(
            url,
            "INSERT INTO app.intake_turns (session_id, n, question_id, question_text, answer) "
            "VALUES (:s, 1, 'follow_up', 'Is this a follow-up for your visit?', 'yes')",
            {"s": sid},
        )
    if slot is not None:  # booked after the session began, as at the kiosk
        await _book(url, slot, str(patient["id"]), appointment)
    for rule in events:
        await _exec(
            url,
            "INSERT INTO app.red_flag_events (session_id, rule_id, matched_text) "
            "VALUES (:s, :r, 'test')",
            {"s": sid, "r": rule},
        )
    return {"id": sid, "token": token_no, "slot": slot, "patient": str(patient["id"])}


async def _cleanup(url: str) -> None:
    ids, patients = MADE["sessions"], MADE["patients"]
    for table in ("doctor_feedback", "learning_reviews", "red_flag_events", "intake_turns"):
        await _exec(
            url, f"DELETE FROM app.{table} WHERE session_id::text = ANY(:ids)", {"ids": ids}
        )
    await _exec(url, "DELETE FROM app.intake_sessions WHERE id::text = ANY(:ids)", {"ids": ids})
    await _exec(
        url, "DELETE FROM his.appointments WHERE patient_id::text = ANY(:p)", {"p": patients}
    )
    await _exec(url, "DELETE FROM his.patients WHERE id::text = ANY(:p)", {"p": patients})


@pytest.fixture(scope="module")
def api(migrated_test_db: str) -> Iterator[str]:
    async def slots() -> None:
        engine = make_engine(migrated_test_db)
        try:
            async with engine.begin() as conn:
                for offset in range(3):
                    await ensure_slots(conn, ist_today() + timedelta(days=offset))
        finally:
            await engine.dispose()

    _run(slots())
    with serve(
        lambda url: create_app(migrated_test_db, his_base_url=url, dev_auth=True,
                               verifier=verifier())
    ) as url:  # fmt: skip
        yield url
    _run(_cleanup(migrated_test_db))


@pytest.fixture
def client(api: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=api, timeout=30) as c:
        yield c


def _audit(url: str, action: str, entity_id: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = _run(_exec(url, "SELECT actor_id, role, before, after FROM "
                                      "app.audit_log WHERE action = :a AND entity_id = :e "
                                      "ORDER BY id", {"a": action, "e": entity_id}))  # fmt: skip
    return rows


def _row(client: httpx.Client, sid: str) -> dict[str, Any] | None:
    items = client.get("/api/staff/queue", headers=DESK).json()["items"]
    return next((i for i in items if i["session_id"] == sid), None)


def _in_learning_queue(client: httpx.Client, sid: str) -> dict[str, Any] | None:
    items = client.get("/api/learning/queue?limit=200", headers=MANAGER).json()["items"]
    return next((i for i in items if i["session_id"] == sid), None)


# ---- the live queue and alerts ----


def test_queue_lists_todays_sessions_with_flags_and_leaves_out_test_traffic(
    client: httpx.Client, migrated_test_db: str
) -> None:
    real = _run(_make(migrated_test_db, "ORTHO", events=("RF-HOTJOINT-01",)))
    test = _run(_make(migrated_test_db, "ORTHO", is_test=True, events=("RF-CARDIAC-02",)))
    body = client.get("/api/staff/queue", headers=DESK).json()
    ids = [i["session_id"] for i in body["items"]]
    assert real["id"] in ids and test["id"] not in ids
    row = _row(client, real["id"])
    assert row is not None
    assert row["token_no"] == real["token"] and row["suggested_name"]
    assert row["confidence"] == 0.86 and row["slot"]["practitioner_name"]
    assert [(f["rule_id"], f["level"]) for f in row["flags"]] == [("RF-HOTJOINT-01", "urgent")]
    assert all(a["session_id"] != test["id"] for a in body["alerts"])
    assert len(body["targets"]) == 8


def test_alerts_show_emergency_and_urgent_and_a_false_alarm_leaves_them(
    client: httpx.Client, migrated_test_db: str
) -> None:
    emergency = _run(_make(migrated_test_db, "CARDIO", status="emergency",
                           events=("RF-CARDIAC-02",)))  # fmt: skip
    unsure = _run(_make(migrated_test_db, "NEURO_HEADACHE", events=("UNSURE-DANGER-SIGN",)))
    alerts = client.get("/api/staff/queue", headers=DESK).json()["alerts"]
    mine = {
        a["session_id"]: a for a in alerts if a["session_id"] in (emergency["id"], unsure["id"])
    }
    assert mine[emergency["id"]]["level"] == "emergency"
    assert mine[unsure["id"]]["level"] == "urgent"
    assert mine[unsure["id"]]["label"] == "Patient wasn't sure about a danger sign – please check"
    event = mine[emergency["id"]]["event_id"]
    r = client.post(f"/api/staff/red-flag-events/{event}/false-alarm",
                    json={"reason": "Patient described an old episode"}, headers=DESK)  # fmt: skip
    assert r.status_code == 200
    alerts = client.get("/api/staff/queue", headers=DESK).json()["alerts"]
    assert all(a["event_id"] != event for a in alerts)
    assert _in_learning_queue(client, emergency["id"]) is not None  # the false alarm is queued


def test_an_emergency_alert_says_who_and_where_then_acknowledge_and_resolve_are_audited(
    client: httpx.Client, migrated_test_db: str
) -> None:
    s = _run(_make(migrated_test_db, "CARDIO", status="emergency", events=("RF-CARDIAC-02",),
                   kiosk="kiosk-1"))  # fmt: skip
    alerts = client.get("/api/staff/queue", headers=DESK).json()["alerts"]
    [alert] = [a for a in alerts if a["session_id"] == s["id"]]
    assert alert["patient"] == {"name": PATIENT_NAME, "age": 52, "sex": "female"}
    assert alert["kiosk_location"] == "Main entrance kiosk, ground floor"
    assert alert["acknowledged_at"] is None and alert["alerted_at"]
    unacked = [a for a in alerts if a["level"] == "emergency" and not a["acknowledged_at"]]
    assert alerts[: len(unacked)] == unacked  # unacknowledged emergencies stay on top
    event = alert["event_id"]
    base = f"/api/staff/red-flag-events/{event}"
    assert client.post(f"{base}/resolve", headers=DESK).status_code == 409  # acknowledge first
    r = client.post(f"{base}/acknowledge", headers=DESK)
    assert r.status_code == 200 and r.json()["acknowledged_by"] == "desk-1 (front desk)"
    assert client.post(f"{base}/acknowledge", headers=DESK).status_code == 409  # once only
    [alert] = [a for a in client.get("/api/staff/queue", headers=DESK).json()["alerts"]
               if a["event_id"] == event]  # fmt: skip
    assert alert["acknowledged_by"] == "desk-1 (front desk)" and alert["acknowledged_at"]
    assert client.post(f"{base}/resolve", headers=DOCTOR).status_code == 403
    assert client.post(f"{base}/resolve", headers=DESK).status_code == 200
    alerts = client.get("/api/staff/queue", headers=DESK).json()["alerts"]
    assert all(a["event_id"] != event for a in alerts)  # resolved: off the active list
    row = _row(client, s["id"])
    assert row is not None and row["flags"][0]["resolved"] is True  # still on the patient's row
    assert client.post(f"{base}/resolve", headers=DESK).status_code == 409
    assert client.post("/api/staff/red-flag-events/999999999/acknowledge",
                       headers=DESK).status_code == 404  # fmt: skip
    [ack] = _audit(migrated_test_db, "alert_acknowledge", str(event))
    [res] = _audit(migrated_test_db, "alert_resolve", str(event))
    assert ack["before"] == {"acknowledged_at": None} and ack["role"] == "front_desk"
    assert res["after"]["resolved_by"] == "desk-1 (front desk)"


def test_queue_rows_carry_the_patient_complaint_follow_up_and_plain_review_notes(
    client: httpx.Client, migrated_test_db: str
) -> None:
    unsure_reason = "priority: unsure on danger sign: the danger-sign checklist"
    unsure = _run(_make(migrated_test_db, "GM", review=unsure_reason))
    low = _run(_make(migrated_test_db, "GM", review="low confidence (top ORTHO 0.55)"))
    follow = _run(_make(migrated_test_db, "ORTHO", follow_up=True))
    row = _row(client, unsure["id"])
    assert row is not None
    assert row["patient"] == {"name": PATIENT_NAME, "age": 52, "sex": "female"}
    assert row["complaint"] == "Knee pain on stairs" and row["follow_up"] is False
    assert row["review_notes"] == ["Patient wasn't sure about a danger sign – please check"]
    row = _row(client, low["id"])
    assert row is not None and row["low_confidence"] is True
    assert row["review_notes"] == ["AI was not sure (below 70%) – please confirm the clinic"]
    row = _row(client, follow["id"])
    assert row is not None and row["follow_up"] is True and row["confidence"] is None


# ---- accept / override ----


def test_accept_confirms_the_clinic_once_and_is_audited(
    client: httpx.Client, migrated_test_db: str
) -> None:
    s = _run(_make(migrated_test_db, "ORTHO"))
    url = f"/api/staff/sessions/{s['id']}/decision"
    r = client.post(url, json={"action": "accept"}, headers=DESK)
    assert r.status_code == 200 and r.json()["decision"] == "accepted"
    assert r.json()["final_target"] == "ORTHO"
    assert client.post(url, json={"action": "accept"}, headers=DESK).status_code == 409
    [card] = _run(_exec(migrated_test_db, "SELECT doctor_card FROM app.intake_sessions "
                        "WHERE id = :s", {"s": s["id"]}))  # fmt: skip
    assert card["doctor_card"]["confirmed_by"] == "desk-1 (front desk)"
    [audit] = _audit(migrated_test_db, "staff_accept", s["id"])
    assert audit["role"] == "front_desk" and audit["after"]["decision"] == "accepted"
    assert _in_learning_queue(client, s["id"]) is None  # nothing to learn from an accept


def test_override_moves_the_booking_feeds_the_learning_queue_and_is_audited(
    client: httpx.Client, migrated_test_db: str
) -> None:
    s = _run(_make(migrated_test_db, "ORTHO"))
    reason = f"Numb feet, {PATIENT_NAME} says both sides; call 9845012345"
    r = client.post(f"/api/staff/sessions/{s['id']}/decision",
                    json={"action": "override", "target": "NEURO_NEUROMUSCULAR",
                          "reason": reason}, headers=DESK)  # fmt: skip
    assert r.status_code == 200
    body = r.json()
    assert body["decision"] == "overridden" and body["final_target"] == "NEURO_NEUROMUSCULAR"
    assert "Meera" not in body["override_reason"] and "9845012345" not in body["override_reason"]
    [moved] = _run(_exec(migrated_test_db, "SELECT d.code, s.slot_id::text AS slot FROM "
                         "app.intake_sessions s JOIN his.slots sl ON sl.id = s.slot_id "
                         "JOIN his.practitioners p ON p.id = sl.practitioner_id "
                         "JOIN his.departments d ON d.id = p.department_id WHERE s.id = :s",
                         {"s": s["id"]}))  # fmt: skip
    assert moved["code"] == "NEURO_NEUROMUSCULAR" and moved["slot"] == body["slot"]["id"]
    old = _run(_exec(migrated_test_db, "SELECT status FROM his.appointments WHERE slot_id = :s",
                     {"s": s["slot"]["id"]}))  # fmt: skip
    assert [o["status"] for o in old] == ["cancelled"]  # the old clinic's slot is free again
    queued = _in_learning_queue(client, s["id"])
    assert queued is not None and [r["code"] for r in queued["reasons"]] == ["staff_override"]
    assert queued["override_reason"] == body["override_reason"]
    [audit] = _audit(migrated_test_db, "staff_override", s["id"])
    assert audit["before"]["suggested_target"] == "ORTHO"
    assert audit["after"]["final_target"] == "NEURO_NEUROMUSCULAR"
    assert len(_audit(migrated_test_db, "staff_rebook", s["id"])) == 1
    row = _row(client, s["id"])
    assert row is not None and row["final_name"] and row["decision"] == "overridden"


def test_override_needs_a_different_known_clinic_and_a_reason(
    client: httpx.Client, migrated_test_db: str
) -> None:
    s = _run(_make(migrated_test_db, "GM"))
    url = f"/api/staff/sessions/{s['id']}/decision"
    for body in (
        {"action": "override", "target": "GM", "reason": "same clinic"},
        {"action": "override", "target": "CARDIO"},
        {"action": "override", "target": "CARDIO", "reason": "  "},
        {"action": "override", "target": "DERMA", "reason": "not one of ours"},
    ):
        assert client.post(url, json=body, headers=DESK).status_code == 422
    test = _run(_make(migrated_test_db, "GM", is_test=True))
    accept = {"action": "accept"}
    url = f"/api/staff/sessions/{test['id']}/decision"
    assert client.post(url, json=accept, headers=DESK).status_code == 404
    emergency = _run(_make(migrated_test_db, "CARDIO", status="emergency"))
    url = f"/api/staff/sessions/{emergency['id']}/decision"
    assert client.post(url, json=accept, headers=DESK).status_code == 409
    url = f"/api/staff/sessions/{s['id']}/decision"
    assert client.post(url, json=accept, headers=DOCTOR).status_code == 403


# ---- undo no-show ----


def test_undo_no_show_for_a_late_arrival_is_audited(
    client: httpx.Client, migrated_test_db: str
) -> None:
    s = _run(_make(migrated_test_db, "GM", appointment="no_show", slot_offset_days=0))
    [appt] = _run(_exec(migrated_test_db, "SELECT id FROM his.appointments WHERE slot_id = :s",
                        {"s": s["slot"]["id"]}))  # fmt: skip
    aid = str(appt["id"])
    listed = client.get("/api/staff/queue", headers=DESK).json()["no_shows"]
    mine = next(n for n in listed if n["appointment_id"] == aid)
    assert mine["patient_name"] == PATIENT_NAME and mine["token_no"] == s["token"]
    url = f"/api/staff/appointments/{aid}/undo-no-show"
    r = client.post(url, json={"reason": "Arrived late, bus was delayed"}, headers=DESK)
    assert r.status_code == 200 and r.json()["status"] == "arrived"
    [now] = _run(_exec(migrated_test_db, "SELECT status, arrived_at FROM his.appointments "
                       "WHERE id = :a", {"a": aid}))  # fmt: skip
    assert now["status"] == "arrived" and now["arrived_at"] is not None
    [audit] = _audit(migrated_test_db, "undo_no_show", aid)
    assert audit["before"] == {"status": "no_show"} and audit["after"]["status"] == "arrived"
    assert audit["after"]["reason"] == "Arrived late, bus was delayed"
    assert client.post(url, json={"reason": "again"}, headers=DESK).status_code == 409
    missing = f"/api/staff/appointments/{uuid.uuid4()}/undo-no-show"
    assert client.post(missing, json={"reason": "who"}, headers=DESK).status_code == 404
    assert client.post(url, json={"reason": "x"}, headers=DESK).status_code == 422  # too short


def test_a_slot_booked_again_shows_the_new_session_not_an_old_test_one(
    client: httpx.Client, migrated_test_db: str
) -> None:
    """An old test session whose booking was cancelled must not hide (or lend its token to) a
    later real session that booked the same slot for the same patient."""
    old = _run(_make(migrated_test_db, "GM", is_test=True, slot_offset_days=0))
    _run(_exec(migrated_test_db, "UPDATE his.appointments SET status = 'cancelled' "
               "WHERE slot_id = :s", {"s": old["slot"]["id"]}))  # fmt: skip
    token = f"T{random.randrange(10**4, 10**5)}"
    [row] = _run(_exec(
        migrated_test_db,
        "INSERT INTO app.intake_sessions (patient_ref, status, suggested_target, token_no, "
        "slot_id) VALUES (:p, 'booked', 'GM', :tok, :slot) RETURNING id",
        {"p": old["patient"], "tok": token, "slot": old["slot"]["id"]},
    ))  # fmt: skip
    MADE["sessions"].append(str(row["id"]))
    aid = _run(_book(migrated_test_db, old["slot"], old["patient"], "no_show"))
    body = client.get("/api/staff/queue", headers=DESK).json()
    mine = [n for n in body["no_shows"] if n["appointment_id"] == aid]
    assert [n["token_no"] for n in mine] == [token]  # listed once, with the new token
    items = {i["session_id"]: i for i in body["items"]}
    assert old["id"] not in items  # test traffic stays out
    assert items[str(row["id"])]["appointment"] == {"id": aid, "status": "no_show"}


# ---- doctor view ----


def _next(client: httpx.Client, clinic: str) -> dict[str, Any]:
    r = client.get("/api/doctor/next", headers=doctor(clinic))
    assert r.status_code == 200
    body: dict[str, Any] = r.json()
    return body


def test_doctor_sees_only_their_clinic_and_calls_in_then_marks_seen(
    client: httpx.Client, migrated_test_db: str
) -> None:
    first = _run(_make(migrated_test_db, "NEURO_STROKE", ticked="I am not sure about one of these",
                       review="low confidence (top NEURO_STROKE 0.52)"))  # fmt: skip
    second = _run(_make(migrated_test_db, "NEURO_STROKE", follow_up=True))
    elsewhere = _run(_make(migrated_test_db, "NEURO_EPILEPSY"))
    me = doctor("NEURO_STROKE")
    body = _next(client, "NEURO_STROKE")
    card = body["patient"]
    assert body["clinic"] == "NEURO_STROKE" and body["clinic_name"]
    assert card["session_id"] == first["id"] and card["status"] == "waiting"
    assert body["waiting"] == 2  # this clinic only
    assert card["patient"] == {"name": PATIENT_NAME, "age": 52, "sex": "female"}
    assert card["low_confidence"] is True and card["confidence"] is None
    assert card["follow_up"] is False and card["last_visit"] is None
    assert card["slot_start"] and card["feedback_given"] is False
    assert card["chief_complaint"] == "Knee pain on stairs" and card["duration"] == "2 weeks"
    assert card["danger_signs_ticked"] == ["I am not sure about one of these"]
    assert [a["question"] for a in card["answers"]] == [
        "Is it worse on stairs?",
        "Did it start after a fall?",
    ]  # as asked, without the checklist (shown on its own)
    assert card["clinic_name"] and card["confirmed_by"] == "Not yet confirmed by staff"
    assert len(body["reasons"]) == 5 and len(body["targets"]) == 8

    # Seen before call-in, or another clinic's patient: refused.
    assert client.post(f"/api/doctor/sessions/{first['id']}/seen", headers=me).status_code == 409
    other = client.post(f"/api/doctor/sessions/{elsewhere['id']}/call-in", headers=me)
    assert other.status_code == 403
    r = client.post(f"/api/doctor/sessions/{first['id']}/call-in", headers=me)
    assert r.status_code == 200 and r.json()["called_in_by"] == "dr-1 (doctor)"
    body = _next(client, "NEURO_STROKE")
    assert body["patient"]["session_id"] == first["id"]
    assert body["patient"]["status"] == "called_in" and body["waiting"] == 1
    busy = client.post(f"/api/doctor/sessions/{second['id']}/call-in", headers=me)
    assert busy.status_code == 409 and first["token"] in busy.json()["detail"]  # one at a time
    up = client.post(f"/api/doctor/sessions/{first['id']}/feedback", json={"thumbs_up": True},
                     headers=me)  # fmt: skip
    assert up.status_code == 201
    assert _next(client, "NEURO_STROKE")["patient"]["feedback_given"] is True  # still in the room
    done = client.post(f"/api/doctor/sessions/{first['id']}/seen", headers=me)
    assert done.status_code == 200 and done.json()["consult_minutes"] >= 0
    again = client.post(f"/api/doctor/sessions/{first['id']}/seen", headers=me)
    assert again.status_code == 409  # already seen
    nxt = _next(client, "NEURO_STROKE")
    assert nxt["patient"]["session_id"] == second["id"] and nxt["patient"]["follow_up"] is True
    assert nxt["waiting"] == 1
    [called] = _audit(migrated_test_db, "doctor_call_in", first["id"])
    [seen] = _audit(migrated_test_db, "doctor_seen", first["id"])
    assert called["role"] == "doctor" and called["before"] == {"called_in_at": None}
    assert seen["after"]["seen_by"] == "dr-1 (doctor)"
    [appt] = _run(_exec(migrated_test_db, "SELECT status FROM his.appointments WHERE slot_id = :s",
                        {"s": first["slot"]["id"]}))  # fmt: skip
    assert appt["status"] == "completed"  # through the HIS adapter: arrived, then completed
    assert _next(client, "NEURO_EPILEPSY")["patient"]["session_id"] == elsewhere["id"]


def test_a_doctor_without_a_clinic_or_another_role_cannot_open_the_queue(
    client: httpx.Client,
) -> None:
    r = client.get("/api/doctor/next", headers=DOCTOR)
    assert r.status_code == 403 and "no clinic" in r.json()["detail"]
    assert client.get("/api/doctor/next", headers=doctor("DERMA")).status_code == 403
    assert client.get("/api/doctor/next", headers=DESK).status_code == 403


def test_follow_up_card_shows_the_last_visit(client: httpx.Client, migrated_test_db: str) -> None:
    s = _run(_make(migrated_test_db, "NEURO_MOVEMENT", follow_up=True))
    [slot] = _run(_exec(
        migrated_test_db,
        "INSERT INTO his.slots (practitioner_id, start_at, end_at) SELECT sl.practitioner_id, "
        "now() - interval '9 days', now() - interval '9 days' + interval '10 minutes' "
        "FROM his.slots sl WHERE sl.id = :s RETURNING id, start_at",
        {"s": s["slot"]["id"]},
    ))  # fmt: skip
    _run(_book(migrated_test_db, slot, s["patient"], "completed"))
    card = _next(client, "NEURO_MOVEMENT")["patient"]
    assert card["session_id"] == s["id"] and card["follow_up"] is True
    assert card["last_visit"]["clinic"] == "NEURO_MOVEMENT" and card["last_visit"]["clinic_name"]
    assert card["last_visit"]["date"] == (ist_today() - timedelta(days=9)).isoformat()


def test_doctor_thumbs_down_needs_a_reason_and_wrong_clinic_needs_the_right_one(
    client: httpx.Client, migrated_test_db: str
) -> None:
    s = _run(_make(migrated_test_db, "GM"))
    url = f"/api/doctor/sessions/{s['id']}/feedback"
    assert client.post(url, json={"thumbs_up": False}, headers=DOCTOR).status_code == 422
    no_label = {"thumbs_up": False, "reason_code": "wrong_clinic"}
    assert client.post(url, json=no_label, headers=DOCTOR).status_code == 422
    stray = {"thumbs_up": False, "reason_code": "other", "correct_target": "CARDIO"}
    assert client.post(url, json=stray, headers=DOCTOR).status_code == 422
    up_with_reason = {"thumbs_up": True, "reason_code": "other"}
    assert client.post(url, json=up_with_reason, headers=DOCTOR).status_code == 422
    bad_clinic = {"thumbs_up": False, "reason_code": "wrong_clinic", "correct_target": "DERMA"}
    assert client.post(url, json=bad_clinic, headers=DOCTOR).status_code == 422
    note = f"{PATIENT_NAME} has chest tightness, phone 9845012345"
    ok = {"thumbs_up": False, "reason_code": "wrong_clinic", "correct_target": "CARDIO",
          "note": note}  # fmt: skip
    assert client.post(url, json=ok, headers=DOCTOR).status_code == 201
    queued = _in_learning_queue(client, s["id"])
    assert queued is not None and queued["doctor_label"] == "CARDIO"
    assert queued["doctor_reason"] == "wrong_clinic"
    stored = queued["doctor_note"]
    assert "Meera" not in stored and "Testpatient" not in stored and "9845012345" not in stored
    assert "chest tightness" in stored  # only the identifying parts are removed
    [audit] = _audit(migrated_test_db, "doctor_feedback", s["id"])
    assert audit["after"]["note"] == stored and audit["after"]["correct_target"] == "CARDIO"


def test_should_have_been_urgent_is_high_priority_and_counted(
    client: httpx.Client, migrated_test_db: str
) -> None:
    s = _run(_make(migrated_test_db, "ORTHO"))
    other = _run(_make(migrated_test_db, "ORTHO"))
    client.post(f"/api/doctor/sessions/{other['id']}/feedback",
                json={"thumbs_up": False, "reason_code": "questions_not_useful"},
                headers=DOCTOR)  # fmt: skip
    r = client.post(f"/api/doctor/sessions/{s['id']}/feedback",
                    json={"thumbs_up": False, "reason_code": "should_be_urgent"},
                    headers=DOCTOR)  # fmt: skip
    assert r.status_code == 201
    items = client.get("/api/learning/queue?limit=200", headers=MANAGER).json()["items"]
    assert items[0]["session_id"] == s["id"] and items[0]["priority"] == "high"
    assert {c["code"] for c in items[0]["reasons"]} == {
        "doctor_thumbs_down",
        "doctor_should_be_urgent",
    }
    normal = next(i for i in items if i["session_id"] == other["id"])
    assert normal["priority"] == "normal"
    panel = client.get("/api/manager/learning", headers=MANAGER).json()
    counts = {c["code"]: c["count"] for c in panel["doctor_thumbs_down_by_reason"]}
    assert counts["should_be_urgent"] >= 1 and counts["questions_not_useful"] >= 1


# ---- sign-in tokens end to end ----


def test_signed_in_roles_open_their_own_screens_only(client: httpx.Client) -> None:
    def call(path: str, role: str) -> int:
        bearer = {"Authorization": f"Bearer {token(role)}"}
        return client.get(path, headers=bearer).status_code

    assert call("/api/staff/queue", "front_desk") == 200
    assert call("/api/staff/queue", "manager") == 200
    assert call("/api/doctor/next", "doctor") == 403  # a doctor account with no clinic set
    clinic = {"Authorization": f"Bearer {token('doctor', clinic='ORTHO')}"}
    assert client.get("/api/doctor/next", headers=clinic).status_code == 200
    assert call("/api/manager/learning", "doctor") == 403  # a doctor cannot open manager pages
    assert call("/api/manager/noshow/high-risk", "doctor") == 403
    assert call("/api/staff/queue", "doctor") == 403
    assert call("/api/doctor/next", "front_desk") == 403
    assert call("/api/manager/learning", "manager") == 200
