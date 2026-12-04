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

from app.agent.demo import serve
from app.config import LLMSettings, configured_models
from app.db.session import make_engine
from app.llm.gateway import Gateway
from app.main import create_app
from app.manager.reports import parse_report
from app.staff.console import IST
from tests.test_auth import verifier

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
    assert last["after"] == {"kill_switch": True, "reason": "AI provider outage"}
    assert on.json()["last_changes"]["kill_switch"]["by"] == "admin-1"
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
    assert last["after"] == {"active_model": target, "reason": "latency test"}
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
