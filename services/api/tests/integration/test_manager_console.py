"""Manager console (T12 Part B, Sections 4-6) on the test database, through a live API server.

KPIs and governance read whatever else is on the local database (the demo morning, other
tests), so these tests compare before and after one change rather than fixed totals. Rows they
make are removed afterwards; audit rows stay (app.audit_log is append-only). Settings are put
back as they were.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.agent.demo import seed, serve
from app.config import LLMSettings, configured_models
from app.db.session import make_engine
from app.llm.gateway import Gateway
from app.main import create_app
from app.manager.reports import parse_report
from app.staff.console import IST
from tests.test_auth import token, verifier

pytestmark = [pytest.mark.integration]

DESK = {"X-Actor-Id": "desk-1", "X-Actor-Role": "front_desk"}
DOCTOR = {"X-Actor-Id": "dr-1", "X-Actor-Role": "doctor", "X-Actor-Clinic": "ORTHO"}
MANAGER = {"X-Actor-Id": "mgr-1", "X-Actor-Role": "manager"}
ADMIN = {"X-Actor-Id": "admin-1", "X-Actor-Role": "admin"}
MADE: dict[str, list[str]] = {"sessions": [], "patients": [], "feedback": []}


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


async def _session(
    url: str, *, is_test: bool, wait_minutes: int, consult_minutes: int, cost: float
) -> str:
    """A session checked in today, called in and seen, with an AI cost row."""
    [patient] = await _exec(
        url,
        "INSERT INTO his.patients (phone, name, age, sex) VALUES (:ph, 'Kpi Testpatient', 40, "
        "'male') RETURNING id",
        {"ph": f"+917{random.randrange(10**8, 10**9)}"},
    )
    MADE["patients"].append(str(patient["id"]))
    now = datetime.now(IST)
    created = now - timedelta(minutes=wait_minutes + consult_minutes + 1)
    called = created + timedelta(minutes=wait_minutes)
    [row] = await _exec(
        url,
        "INSERT INTO app.intake_sessions (patient_ref, status, suggested_target, final_target, "
        "decision, is_test, created_at, called_in_at, called_in_by, seen_at, seen_by) VALUES "
        "(:p, 'booked', 'ORTHO', 'ORTHO', 'accepted', :t, :c, :ci, 'dr-1', :s, 'dr-1') "
        "RETURNING id",
        {"p": str(patient["id"]), "t": is_test, "c": created, "ci": called,
         "s": called + timedelta(minutes=consult_minutes)},
    )  # fmt: skip
    sid = str(row["id"])
    MADE["sessions"].append(sid)
    await _exec(
        url,
        "INSERT INTO app.ai_session_metrics (session_id, model, llm_calls, cost_inr, "
        "questions_asked, cap_hit) VALUES (:s, 'test-model', 3, :cost, 3, false)",
        {"s": sid, "cost": cost},
    )
    return sid


async def _cleanup(url: str) -> None:
    ids, patients = MADE["sessions"], MADE["patients"]
    await _exec(url, "DELETE FROM app.ai_session_metrics WHERE session_id::text = ANY(:i)",
                {"i": ids})  # fmt: skip
    await _exec(url, "DELETE FROM app.intake_sessions WHERE id::text = ANY(:i)", {"i": ids})
    await _exec(url, "DELETE FROM his.patients WHERE id::text = ANY(:p)", {"p": patients})
    await _exec(url, "DELETE FROM app.staff_feedback WHERE id::text = ANY(:f)",
                {"f": MADE["feedback"]})  # fmt: skip


@pytest.fixture(scope="module")
def api(migrated_test_db: str) -> Iterator[str]:
    [before] = _run(_exec(migrated_test_db, "SELECT kill_switch, active_model FROM app.settings"))
    with serve(
        lambda url: create_app(migrated_test_db, his_base_url=url, dev_auth=True,
                               verifier=verifier())
    ) as url:  # fmt: skip
        yield url
    _run(_cleanup(migrated_test_db))
    _run(_exec(migrated_test_db, "UPDATE app.settings SET kill_switch = :k, active_model = :m",
               {"k": before["kill_switch"], "m": before["active_model"]}))  # fmt: skip


@pytest.fixture
def client(api: str) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=api, timeout=30) as c:
        yield c


def _audit(url: str, action: str) -> list[dict[str, Any]]:
    sql = "SELECT actor_id, role, before, after FROM app.audit_log WHERE action = :a ORDER BY id"
    rows: list[dict[str, Any]] = _run(_exec(url, sql, {"a": action}))
    return rows


# ---- roles (Section 6: each role sees only its views) ----


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        ("/api/manager/kpis", {"manager", "admin"}),
        ("/api/governance/metrics", {"manager", "admin"}),
        ("/api/governance/reports/model-card", {"manager", "admin"}),
        ("/api/admin/settings", {"admin"}),
        ("/api/manager/noshow/high-risk", {"front_desk", "manager", "admin"}),  # desk calls
    ],
)
def test_each_role_opens_only_its_views(client: httpx.Client, path: str, allowed: set[str]) -> None:
    for headers in (DESK, DOCTOR, MANAGER, ADMIN):
        status = client.get(path, headers=headers).status_code
        assert (status == 200) == (headers["X-Actor-Role"] in allowed), (path, headers, status)


def test_switches_and_settings_are_admin_only(client: httpx.Client) -> None:
    body = {"on": True, "reason": "testing"}
    for headers in (DESK, DOCTOR, MANAGER):
        assert client.post("/api/admin/kill-switch", json=body, headers=headers).status_code == 403
        assert client.post("/api/admin/model", json={"model": "x/y", "reason": "test"},
                           headers=headers).status_code == 403  # fmt: skip


# ---- KPIs and governance: real traffic counts, test traffic only in its own count ----


def test_test_traffic_is_left_out_except_its_own_count(
    client: httpx.Client, migrated_test_db: str
) -> None:
    kpis = client.get("/api/manager/kpis", headers=MANAGER).json()
    gov = client.get("/api/governance/metrics", headers=MANAGER).json()
    _run(_session(migrated_test_db, is_test=True, wait_minutes=500, consult_minutes=90, cost=9.0))
    kpis2 = client.get("/api/manager/kpis", headers=MANAGER).json()
    gov2 = client.get("/api/governance/metrics", headers=MANAGER).json()
    assert kpis2["wait_minutes"] == kpis["wait_minutes"]
    assert kpis2["consult_minutes"] == kpis["consult_minutes"]
    assert gov2["cost"] == gov["cost"]
    assert gov2["test_traffic"]["today"] == gov["test_traffic"]["today"] + 1
    assert gov2["test_traffic"]["window"] == gov["test_traffic"]["window"] + 1


def test_a_real_consult_counts_in_wait_consult_and_cost(
    client: httpx.Client, migrated_test_db: str
) -> None:
    kpis = client.get("/api/manager/kpis", headers=MANAGER).json()
    gov = client.get("/api/governance/metrics", headers=MANAGER).json()
    _run(_session(migrated_test_db, is_test=False, wait_minutes=20, consult_minutes=7, cost=0.12))
    kpis2 = client.get("/api/manager/kpis", headers=MANAGER).json()
    gov2 = client.get("/api/governance/metrics", headers=MANAGER).json()
    assert kpis2["wait_minutes"]["patients"] == kpis["wait_minutes"]["patients"] + 1
    assert kpis2["consult_minutes"]["consults"] == kpis["consult_minutes"]["consults"] + 1
    assert gov2["cost"]["sessions"] == gov["cost"]["sessions"] + 1
    assert len(kpis2["wait_minutes"]["trend"]) == 7
    today = kpis2["wait_minutes"]["trend"][-1]
    assert today["date"] == kpis2["to"] and today["value"] is not None


def test_reference_values_come_from_the_database_and_say_when_simulated(
    client: httpx.Client, migrated_test_db: str
) -> None:
    sql = "SELECT value FROM app.reference_values WHERE key = 'opd_fee_inr'"
    [fee] = _run(_exec(migrated_test_db, sql))
    gov = client.get("/api/governance/metrics", headers=MANAGER).json()
    assert gov["cost"]["fee_inr"] == fee["value"]
    kpis = client.get("/api/manager/kpis", headers=MANAGER).json()
    assert kpis["consult_minutes"]["baseline"] is not None
    assert kpis["consult_minutes"]["simulated"] is True  # the baseline is a demo assumption


def test_governance_shows_versions_waivers_and_the_latest_eval(client: httpx.Client) -> None:
    change = client.get("/api/governance/metrics", headers=MANAGER).json()["change"]
    assert change["prompt_version"] == "next_step.v6"
    assert set(change["models"]) == {"primary", "fallback", "first"}
    assert all(w["expires"] >= "2026-12-04" for w in change["waivers"])
    report = client.get("/api/governance/reports/eval", headers=MANAGER)
    if change["last_eval"] is None:
        assert report.status_code == 404
    else:
        assert report.json()["name"] == change["last_eval"]["name"]
        assert "## Gates" in report.json()["markdown"]


# ---- admin switches: audited ----


def test_kill_switch_is_audited_and_refuses_a_repeat(
    client: httpx.Client, migrated_test_db: str
) -> None:
    start = client.get("/api/admin/settings", headers=ADMIN).json()
    if start["kill_switch"]:
        client.post("/api/admin/kill-switch", json={"on": False, "reason": "reset"}, headers=ADMIN)
    on = client.post("/api/admin/kill-switch", json={"on": True, "reason": "AI provider outage"},
                     headers=ADMIN)  # fmt: skip
    assert on.status_code == 200 and on.json()["kill_switch"] is True
    last = _audit(migrated_test_db, "kill_switch")[-1]
    assert last["actor_id"] == "admin-1" and last["role"] == "admin"
    assert last["before"] == {"kill_switch": False}
    assert last["after"] == {"kill_switch": True, "reason": "AI provider outage", "by_email": None}
    change = on.json()["last_changes"]["kill_switch"]
    assert change["by"] == "admin-1" and change["seed"] is False
    again = client.post("/api/admin/kill-switch", json={"on": True, "reason": "again"},
                        headers=ADMIN)  # fmt: skip
    assert again.status_code == 409
    assert client.post("/api/admin/kill-switch", json={"on": False, "reason": "x"},
                       headers=ADMIN).status_code == 422  # a reason is required  # fmt: skip
    off = client.post("/api/admin/kill-switch", json={"on": False, "reason": "provider back"},
                      headers=ADMIN)  # fmt: skip
    assert off.json()["kill_switch"] is False


def test_model_switch_is_audited_and_only_allows_the_configured_models(
    client: httpx.Client, migrated_test_db: str
) -> None:
    primary, fallback = configured_models()
    settings = client.get("/api/admin/settings", headers=ADMIN).json()
    assert [m["model"] for m in settings["models"]] == [primary, fallback]
    bad = client.post("/api/admin/model", json={"model": "gemini/other", "reason": "try"},
                      headers=ADMIN)  # fmt: skip
    assert bad.status_code == 422
    target = fallback if settings["active_model"] == primary else primary
    moved = client.post("/api/admin/model", json={"model": target, "reason": "latency test"},
                        headers=ADMIN)  # fmt: skip
    assert moved.status_code == 200 and moved.json()["active_model"] == target
    last = _audit(migrated_test_db, "model_switch")[-1]
    assert last["after"] == {"active_model": target, "reason": "latency test", "by_email": None}
    assert last["before"] == {"active_model": settings["active_model"]}
    back = client.post("/api/admin/model", json={"model": settings["active_model"],
                       "reason": "back"}, headers=ADMIN)  # fmt: skip
    assert back.status_code == 200


def test_the_gateway_tries_the_switched_model_first() -> None:
    settings = LLMSettings(usd_inr_rate=85.0, primary_model="a/one", fallback_model="b/two")
    gateway = Gateway(settings)
    assert gateway.plan() == ["a/one", "b/two"]
    assert gateway.plan("b/two") == ["b/two", "a/one"]
    assert gateway.plan("c/unknown") == ["a/one", "b/two"]


# ---- staff feedback ----


def test_staff_feedback_is_stored_redacted_audited_and_counted(
    client: httpx.Client, migrated_test_db: str
) -> None:
    before = client.get("/api/manager/kpis", headers=MANAGER).json()["satisfaction"]["ratings"]
    made = client.post("/api/staff/feedback", headers=DESK,
                       json={"score": 4, "comment": "Call me on 9876543210 if needed"})  # fmt: skip
    assert made.status_code == 201
    MADE["feedback"].append(str(made.json()["id"]))
    [row] = _run(_exec(migrated_test_db, "SELECT role, actor_id, comment, simulated FROM "
                       "app.staff_feedback WHERE id = :i", {"i": made.json()["id"]}))  # fmt: skip
    assert row["role"] == "front_desk" and row["actor_id"] == "desk-1"
    assert "9876543210" not in row["comment"] and row["simulated"] is False
    assert _audit(migrated_test_db, "staff_feedback")[-1]["actor_id"] == "desk-1"
    after = client.get("/api/manager/kpis", headers=MANAGER).json()["satisfaction"]["ratings"]
    assert after == before + 1
    assert client.post("/api/staff/feedback", headers=DOCTOR, json={"score": 6}).status_code == 422


# ---- no-show list: which scorer is in use ----


def test_the_no_show_list_says_which_scorer_is_in_use(client: httpx.Client) -> None:
    scorer = client.get("/api/manager/noshow/high-risk", headers=MANAGER).json()["scorer"]
    assert scorer["method"] in {"model", "rules"}
    if scorer["method"] == "rules":
        assert scorer["message"].endswith("simple rules in use")


# ---- eval report parsing ----

REPORT = """# Eval report — 2026-12-04 15:11

**Result: PASS** (8 of 12 gates passed, 4 waived; deploy may proceed)

## Gates

| Metric | Value | Gate | Pass |
|---|---|---|---|
| Routing top-1 accuracy | 0.810 | ≥ 0.85 | waived (W-02) |
| Red-flag recall | 1.000 | ≥ 1.00 | yes |
| Question relevance, judge average (1-5) | n/a | ≥ 4.00 | **NO** |

## Routing

| Cases | Routed |
|---|---|
| 1 | 2 |
"""


def test_a_report_gate_table_is_read_and_scripted_reports_are_ignored() -> None:
    report = parse_report("2026-12-04-1511-real-9a4f745b1874.md", REPORT)
    assert report is not None and report.passed and report.git_sha == "9a4f745b1874"
    assert report.date == "2026-12-04 15:11"
    assert [g.result for g in report.gates] == ["waived", "passed", "failed"]
    assert report.gate("routing top-1 accuracy") is not None
    assert report.gates[0].waiver == "W-02" and report.gates[2].value is None
    assert parse_report("2026-12-04-1511-scripted-9a4f745b1874.md", REPORT) is None
    assert parse_report("../secrets-real-abcdef1.md", REPORT) is None


# ---- step 2c: status words, "so what" lines, alerts, verdict, learning queue age ----


async def _alert(url: str, sid: str, *, ack_minutes: int | None) -> None:
    alerted = datetime.now(IST) - timedelta(minutes=10)
    await _exec(
        url,
        "INSERT INTO app.red_flag_events (session_id, rule_id, matched_text, alerted_at, "
        "acknowledged_at, acknowledged_by) VALUES (:s, 'RF-CARDIAC-01', 'test', :at, :ack, :by)",
        {"s": sid, "at": alerted,
         "ack": alerted + timedelta(minutes=ack_minutes) if ack_minutes is not None else None,
         "by": "desk-1" if ack_minutes is not None else None},
    )  # fmt: skip


def test_every_kpi_card_has_a_status_word_and_a_so_what_count(client: httpx.Client) -> None:
    kpis = client.get("/api/manager/kpis", headers=MANAGER).json()
    for card in ("wait_minutes", "consult_minutes", "no_show_rate", "allocation", "satisfaction"):
        assert kpis[card]["status"] in {"improving", "stable", "attention", None}
    assert kpis["wait_minutes"]["detail"]["minutes"] == 30
    assert kpis["allocation"]["detail"]["of"] <= 20  # the last 20 clinic decisions
    assert kpis["satisfaction"]["detail"]["score"] == 4
    assert kpis["noshow_scorer"]["method"] in {"model", "rules"}


def test_a_long_real_wait_counts_in_the_so_what_line_and_test_traffic_does_not(
    client: httpx.Client, migrated_test_db: str
) -> None:
    before = client.get("/api/manager/kpis", headers=MANAGER).json()["wait_minutes"]["detail"]
    _run(_session(migrated_test_db, is_test=True, wait_minutes=45, consult_minutes=5, cost=0.1))
    same = client.get("/api/manager/kpis", headers=MANAGER).json()["wait_minutes"]["detail"]
    assert same == before
    _run(_session(migrated_test_db, is_test=False, wait_minutes=45, consult_minutes=5, cost=0.1))
    after = client.get("/api/manager/kpis", headers=MANAGER).json()["wait_minutes"]["detail"]
    assert after["over"] == before["over"] + 1 and after["of"] == before["of"] + 1


def test_alerts_open_now_match_the_front_desk_and_acknowledge_time_is_averaged(
    client: httpx.Client, migrated_test_db: str
) -> None:
    before = client.get("/api/manager/kpis", headers=MANAGER).json()["alerts"]
    open_sid = _run(_session(migrated_test_db, is_test=False, wait_minutes=1, consult_minutes=1,
                             cost=0.1))  # fmt: skip
    _run(_alert(migrated_test_db, open_sid, ack_minutes=None))
    acked_sid = _run(_session(migrated_test_db, is_test=False, wait_minutes=1, consult_minutes=1,
                              cost=0.1))  # fmt: skip
    _run(_alert(migrated_test_db, acked_sid, ack_minutes=4))
    test_sid = _run(_session(migrated_test_db, is_test=True, wait_minutes=1, consult_minutes=1,
                             cost=0.1))  # fmt: skip
    _run(_alert(migrated_test_db, test_sid, ack_minutes=None))  # test traffic: left out
    after = client.get("/api/manager/kpis", headers=MANAGER).json()["alerts"]
    assert after["open_now"] == before["open_now"] + 2  # acknowledged is still open
    assert after["acknowledged"] == before["acknowledged"] + 1
    assert after["avg_ack_minutes"] is not None
    desk = client.get("/api/staff/queue", headers=DESK).json()
    assert after["open_now"] == len(desk["alerts"])  # the same rule as the front desk
    try:
        assert set(after) == {"open_now", "open_simulated", "avg_ack_minutes", "acknowledged",
                              "simulated"}  # fmt: skip
    finally:
        _run(_exec(migrated_test_db, "DELETE FROM app.red_flag_events WHERE session_id::text = "
                   "ANY(:i)", {"i": [open_sid, acked_sid, test_sid]}))  # fmt: skip


def test_governance_has_a_verdict_from_the_latest_report_and_the_scorer_state(
    client: httpx.Client,
) -> None:
    gov = client.get("/api/governance/metrics", headers=MANAGER).json()
    verdict, last = gov["verdict"], gov["change"]["last_eval"]
    if last is None:
        assert verdict == {"available": False}
    else:
        assert verdict["report"] == last["name"] and verdict["safety_total"] == 3
        waived = verdict["waived"]
        assert waived == 0 or verdict["waived_until"] in {w["expires"] for w in
                                                          gov["change"]["waivers"]}  # fmt: skip
    assert gov["noshow_scorer"]["method"] in {"model", "rules"}


def test_the_learning_panel_says_how_old_the_oldest_waiting_case_is(client: httpx.Client) -> None:
    panel = client.get("/api/manager/learning", headers=MANAGER).json()
    if panel["queue_pending_total"] == 0:
        assert panel["queue_oldest_days"] is None
    else:
        assert panel["queue_oldest_days"] >= 0
    assert isinstance(panel["queue_simulated"], bool)


# ---- step 2c item 7: the no-show list's "Done" tick ----


async def _tomorrow_appointment(url: str) -> str:
    """A booked appointment tomorrow in a demo clinic, for a test patient."""
    await seed(url)  # the demo clinics' slots for the next days (idempotent)
    [patient] = await _exec(
        url,
        "INSERT INTO his.patients (phone, name, age, sex) VALUES (:ph, 'Tick Testpatient', 50, "
        "'female') RETURNING id",
        {"ph": f"+917{random.randrange(10**8, 10**9)}"},
    )
    MADE["patients"].append(str(patient["id"]))
    tomorrow = (datetime.now(IST) + timedelta(days=1)).date()
    [row] = await _exec(
        url,
        "INSERT INTO his.appointments (slot_id, patient_id, status, channel, booked_at, "
        "slot_start) SELECT sl.id, :p, 'booked', 'pre_booked', now(), sl.start_at "
        "FROM his.slots sl "
        "JOIN his.practitioners pr ON pr.id = sl.practitioner_id "
        "WHERE pr.name = 'Dr Demo GM' AND (sl.start_at AT TIME ZONE 'Asia/Kolkata')::date = :d "
        "AND NOT EXISTS (SELECT 1 FROM his.appointments a WHERE a.slot_id = sl.id "
        "AND a.status <> 'cancelled') ORDER BY sl.start_at DESC LIMIT 1 RETURNING id",
        {"p": str(patient["id"]), "d": tomorrow},
    )
    return str(row["id"])


def test_the_done_tick_is_audited_refuses_a_repeat_and_only_staff_roles_may_tick(
    client: httpx.Client, migrated_test_db: str
) -> None:
    appointment = _run(_tomorrow_appointment(migrated_test_db))
    path = f"/api/manager/noshow/{appointment}/contacted"
    try:
        assert client.post(path, json={"done": True}, headers=DOCTOR).status_code == 403
        ticked = client.post(path, json={"done": True}, headers=DESK)
        assert ticked.status_code == 200 and ticked.json()["contacted"]["by"] == "desk-1"
        assert client.post(path, json={"done": True}, headers=MANAGER).status_code == 409
        audit = [r for r in _audit(migrated_test_db, "noshow_contacted")][-1]
        assert audit["actor_id"] == "desk-1" and audit["role"] == "front_desk"
        assert (
            audit["before"] == {"contacted": None} and audit["after"]["contacted"]["by"] == "desk-1"
        )
        unticked = client.post(path, json={"done": False}, headers=ADMIN)
        assert unticked.status_code == 200 and unticked.json()["contacted"] is None
        last = _audit(migrated_test_db, "noshow_contacted")[-1]
        assert last["actor_id"] == "admin-1" and last["after"] == {"contacted": None}
        assert client.post(path, json={"done": False}, headers=ADMIN).status_code == 409
        missing = "/api/manager/noshow/00000000-0000-0000-0000-000000000000/contacted"
        assert client.post(missing, json={"done": True}, headers=DESK).status_code == 404
        assert client.post(path, json={"done": "yes", "x": 1}, headers=DESK).status_code == 422
    finally:
        _run(_exec(migrated_test_db, "DELETE FROM his.appointments WHERE id = :a",
                   {"a": appointment}))  # fmt: skip


def test_the_high_risk_list_says_which_were_contacted(client: httpx.Client) -> None:
    found = client.get("/api/manager/noshow/high-risk", headers=MANAGER).json()
    assert found["contacted"] == sum(1 for i in found["high_risk"] if i["contacted"])
    assert all("contacted" in i for i in found["high_risk"])


# ---- "Last changed by": a readable name, never the raw user id ----


def test_a_signed_in_admin_change_carries_the_email_and_a_demo_reset_is_the_seed(
    client: httpx.Client, migrated_test_db: str
) -> None:
    signed_in = {"Authorization": f"Bearer {token('admin', email='admin@demo-hospital.test')}"}
    start = client.get("/api/admin/settings", headers=ADMIN).json()
    flip = not start["kill_switch"]
    changed = client.post("/api/admin/kill-switch", json={"on": flip, "reason": "name test"},
                          headers=signed_in)  # fmt: skip
    assert changed.status_code == 200
    who = changed.json()["last_changes"]["kill_switch"]
    assert who["by_email"] == "admin@demo-hospital.test" and who["role"] == "admin"
    assert who["seed"] is False
    # `make demo-day` puts the setting back as the seed: that change is shown as the seed's.
    _run(_exec(
        migrated_test_db,
        "INSERT INTO app.audit_log (actor_id, role, action, entity, entity_id, before, after) "
        "VALUES ('demo-day-seed', 'admin', 'settings_reset', 'settings', '1', "
        "CAST(:b AS jsonb), CAST(:a AS jsonb))",
        {"b": f'{{"kill_switch": {str(flip).lower()}, "active_model": "x"}}',
         "a": f'{{"kill_switch": {str(start["kill_switch"]).lower()}, "active_model": "x"}}'},
    ))  # fmt: skip
    _run(_exec(migrated_test_db, "UPDATE app.settings SET kill_switch = :k",
               {"k": start["kill_switch"]}))  # fmt: skip
    after = client.get("/api/admin/settings", headers=ADMIN).json()["last_changes"]
    assert after["kill_switch"]["seed"] is True and after["kill_switch"]["by_email"] is None
    # The reset did not change the model order, so the model's last change is not the seed's.
    assert after["model_switch"] is None or after["model_switch"]["seed"] is False
