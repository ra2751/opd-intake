"""The numbers on the manager console (T12 Part B, Section 5): OPD KPIs and AI governance.

Every number comes from a database table or an eval report (app/manager/reports.py); nothing
is typed into code. Test traffic (`intake_sessions.is_test`: evals, CI, demos with
--test-traffic) is left out of every figure except the separate "test traffic" count. A value
built from any row a seeding script wrote (`simulated`), or compared with a simulated
reference value, carries `simulated: true`, and the screen labels it "Simulated".

Days are India days (Asia/Kolkata). Trends are one value per day, oldest first, with None for a
day that has no data (the screen shows a gap, never a made-up zero).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent.runtime import NEXT_STEP_PROMPT
from app.config import configured_models
from app.evals.waivers import load_waivers
from app.manager import insights, reports
from app.manager.settings import get_settings
from app.ml.store import scorer_status
from app.questions.bank import load_bank
from app.safety.rules import UNSURE_SIGN_ID, load_rules
from app.staff.console import day_bounds, ist_today

DAY: Final[str] = "(({col}) AT TIME ZONE 'Asia/Kolkata')::date"
REAL: Final[str] = "NOT s.is_test"
NO_SHOW_GRACE: Final[str] = "interval '30 minutes'"  # same grace as `make mark-no-shows`
EVAL_HISTORY: Final[int] = 5


def _window(days: int, today: date | None = None) -> tuple[list[date], datetime, datetime]:
    today = today or ist_today()
    dates = [today - timedelta(days=n) for n in range(days - 1, -1, -1)]
    return dates, day_bounds(dates[0])[0], day_bounds(today)[1]


def _round(value: Any, places: int = 2) -> float | None:
    return None if value is None else round(float(value), places)


def _trend(rows: list[Any], dates: list[date], places: int = 2) -> list[dict[str, Any]]:
    by_day = {r["day"]: r["value"] for r in rows}
    return [{"date": d.isoformat(), "value": _round(by_day.get(d), places)} for d in dates]


async def _daily(
    conn: AsyncConnection, sql: str, dates: list[date], start: datetime, end: datetime
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run a query that returns (day, value, n, simulated) rows plus one overall row (day NULL,
    from GROUPING SETS): the trend and the window total."""
    rows = list((await conn.execute(text(sql), {"s": start, "e": end})).mappings())
    total = next((r for r in rows if r["day"] is None), None)
    days = [r for r in rows if r["day"] is not None]
    overall = {
        "value": total["value"] if total else None,
        "n": int(total["n"]) if total else 0,
        "simulated": bool(total["simulated"]) if total else False,
    }
    return _trend(days, dates), overall


async def reference_values(conn: AsyncConnection) -> dict[str, dict[str, Any]]:
    rows = await conn.execute(
        text("SELECT key, value, unit, note, simulated FROM app.reference_values")
    )
    return {
        r["key"]: {"value": r["value"], "unit": r["unit"], "note": r["note"],
                   "simulated": r["simulated"]}
        for r in rows.mappings()
    }  # fmt: skip


# ---- shared measures ------------------------------------------------------------------------


def _override_sql() -> str:
    day = DAY.format(col="s.created_at")
    return (
        f"SELECT {day} AS day, "
        "avg(CASE WHEN s.final_target <> s.suggested_target THEN 1.0 ELSE 0.0 END) AS value, "
        "count(*) AS n, bool_or(s.simulated) AS simulated FROM app.intake_sessions s "
        f"WHERE {REAL} AND s.final_target IS NOT NULL AND s.suggested_target IS NOT NULL "
        "AND s.created_at >= :s AND s.created_at < :e GROUP BY GROUPING SETS ((1), ())"
    )


async def override_rate(
    conn: AsyncConnection, dates: list[date], start: datetime, end: datetime
) -> dict[str, Any]:
    trend, overall = await _daily(conn, _override_sql(), dates, start, end)
    return {"value": _round(overall["value"], 4), "decided": overall["n"],
            "simulated": overall["simulated"], "trend": trend}  # fmt: skip


def _latest_report() -> reports.EvalReport | None:
    found = reports.real_reports()
    return found[0] if found else None


def _gate_value(report: reports.EvalReport | None, label: str) -> dict[str, Any] | None:
    if report is None:
        return None
    row = report.gate(label)
    if row is None:
        return None
    return row.as_dict() | {"report": report.name, "date": report.date, "git_sha": report.git_sha}


# ---- OPD KPIs -------------------------------------------------------------------------------


async def kpis(conn: AsyncConnection, days: int = 7, today: date | None = None) -> dict[str, Any]:
    dates, start, end = _window(days, today)
    refs = await reference_values(conn)

    wait_day = DAY.format(col="s.called_in_at")
    wait_trend, wait = await _daily(
        conn,
        f"SELECT {wait_day} AS day, "
        "avg(extract(epoch FROM s.called_in_at - s.created_at) / 60) AS value, count(*) AS n, "
        "bool_or(s.simulated) AS simulated FROM app.intake_sessions s "
        f"WHERE {REAL} AND s.called_in_at >= :s AND s.called_in_at < :e "
        "GROUP BY GROUPING SETS ((1), ())",
        dates, start, end,
    )  # fmt: skip

    seen_day = DAY.format(col="s.seen_at")
    consult_trend, consult = await _daily(
        conn,
        f"SELECT {seen_day} AS day, "
        "avg(extract(epoch FROM s.seen_at - s.called_in_at) / 60) AS value, count(*) AS n, "
        "bool_or(s.simulated) AS simulated FROM app.intake_sessions s "
        f"WHERE {REAL} AND s.seen_at >= :s AND s.seen_at < :e "
        "GROUP BY GROUPING SETS ((1), ())",
        dates, start, end,
    )  # fmt: skip
    baseline = refs.get("consult_minutes_baseline")

    slot_day = DAY.format(col="a.slot_start")
    noshow_trend, noshow = await _daily(
        conn,
        f"SELECT {slot_day} AS day, "
        "avg(CASE WHEN a.status = 'no_show' THEN 1.0 ELSE 0.0 END) AS value, count(*) AS n, "
        "bool_or(s.simulated) AS simulated FROM his.appointments a "
        "JOIN app.intake_sessions s ON s.slot_id = a.slot_id "
        f"WHERE {REAL} AND a.status IN ('no_show', 'arrived', 'completed') "
        f"AND a.slot_start >= :s AND a.slot_start < :e AND a.slot_start < now() - {NO_SHOW_GRACE} "
        "GROUP BY GROUPING SETS ((1), ())",
        dates, start, end,
    )  # fmt: skip

    feedback_day = DAY.format(col="f.at")
    sat_trend, sat = await _daily(
        conn,
        f"SELECT {feedback_day} AS day, avg(f.score) AS value, count(*) AS n, "
        "bool_or(f.simulated) AS simulated FROM app.staff_feedback f "
        "WHERE f.at >= :s AND f.at < :e GROUP BY GROUPING SETS ((1), ())",
        dates, start, end,
    )  # fmt: skip

    latest = _latest_report()
    override = await override_rate(conn, dates, start, end)
    details = await insights.kpi_details(conn, start, end)
    status = insights.trend_status
    return {
        "days": days,
        "from": dates[0].isoformat(),
        "to": dates[-1].isoformat(),
        "wait_minutes": {
            "value": _round(wait["value"], 1), "patients": wait["n"],
            "simulated": wait["simulated"], "trend": wait_trend,
            "status": status(wait_trend, lower_is_better=True), "detail": details["wait"],
        },
        "consult_minutes": {
            "with_kiosk": _round(consult["value"], 1), "consults": consult["n"],
            "baseline": baseline["value"] if baseline else None,
            "baseline_note": baseline["note"] if baseline else None,
            "simulated": consult["simulated"] or bool(baseline and baseline["simulated"]),
            "trend": consult_trend,
            "status": status(consult_trend, lower_is_better=True),
        },
        "no_show_rate": {
            "value": _round(noshow["value"], 4), "appointments": noshow["n"],
            "simulated": noshow["simulated"], "trend": noshow_trend,
            "status": status(noshow_trend, lower_is_better=True), "detail": details["no_show"],
        },
        "allocation": {
            "eval_top1": _gate_value(latest, "Routing top-1 accuracy"),
            "override": override,
            "status": status(override["trend"], lower_is_better=True),
            "detail": details["allocation"],
        },
        "satisfaction": {
            "value": _round(sat["value"], 2), "ratings": sat["n"],
            "simulated": sat["simulated"], "trend": sat_trend,
            "status": status(sat_trend, lower_is_better=False), "detail": details["satisfaction"],
        },
        "alerts": await insights.alert_summary(conn, start, end),
        "noshow_scorer": await scorer_status(conn),
    }  # fmt: skip


# ---- AI governance --------------------------------------------------------------------------


async def _cost(conn: AsyncConnection, dates: list[date], start: datetime, end: datetime,
                fee: dict[str, Any] | None) -> dict[str, Any]:  # fmt: skip
    row = (
        (
            await conn.execute(
                text(
                    "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY m.cost_inr) AS p50, "
                    "percentile_cont(0.95) WITHIN GROUP (ORDER BY m.cost_inr) AS p95, "
                    "count(*) AS n, coalesce(sum(m.cost_inr), 0) AS total, "
                    "coalesce(bool_or(s.simulated), false) AS simulated "
                    "FROM app.ai_session_metrics m "
                    "JOIN app.intake_sessions s ON s.id = m.session_id "
                    f"WHERE {REAL} AND s.created_at >= :s AND s.created_at < :e"
                ),
                {"s": start, "e": end},
            )
        )
        .mappings()
        .one()
    )
    day = DAY.format(col="s.created_at")
    spend = await conn.execute(
        text(
            f"SELECT {day} AS day, sum(m.cost_inr) AS value FROM app.ai_session_metrics m "
            f"JOIN app.intake_sessions s ON s.id = m.session_id WHERE {REAL} "
            "AND s.created_at >= :s AND s.created_at < :e GROUP BY 1"
        ),
        {"s": start, "e": end},
    )
    p50 = _round(row["p50"], 4)
    fee_value = fee["value"] if fee else None
    return {
        "sessions": int(row["n"]),
        "p50_inr": p50,
        "p95_inr": _round(row["p95"], 4),
        "total_inr": _round(row["total"], 2),
        "daily_spend": _trend(list(spend.mappings()), dates),
        "fee_inr": fee_value,
        "fee_note": fee["note"] if fee else None,
        "p50_share_of_fee": _round(p50 / fee_value, 4) if p50 is not None and fee_value else None,
        "simulated": bool(row["simulated"]),
    }


async def _rate(conn: AsyncConnection, sql: str, start: datetime, end: datetime) -> dict[str, Any]:
    row = (await conn.execute(text(sql), {"s": start, "e": end})).mappings().one()
    total = int(row["total"])
    hits = int(row["hits"])
    return {
        "value": round(hits / total, 4) if total else None,
        "count": hits,
        "of": total,
        "simulated": bool(row["simulated"]),
    }


async def _red_flags_today(conn: AsyncConnection) -> dict[str, Any]:
    start, end = day_bounds(ist_today())
    rows = await conn.execute(
        text(
            "SELECT e.rule_id, count(*) AS n, "
            "count(*) FILTER (WHERE e.false_alarm) AS false_alarms, "
            "bool_or(s.simulated) AS simulated FROM app.red_flag_events e "
            f"JOIN app.intake_sessions s ON s.id = e.session_id WHERE {REAL} "
            "AND e.alerted_at >= :s AND e.alerted_at < :e GROUP BY 1 ORDER BY 2 DESC, 1"
        ),
        {"s": start, "e": end},
    )
    rules = {r.id: r for r in load_rules().rules}
    items = []
    for m in rows.mappings():
        rule = rules.get(m["rule_id"])
        level = (
            "unsure" if m["rule_id"] == UNSURE_SIGN_ID else (rule.level if rule else "emergency")
        )
        items.append({
            "rule_id": m["rule_id"],
            "label": rule.description if rule else "Patient not sure about a danger sign",
            "level": level, "count": int(m["n"]), "false_alarms": int(m["false_alarms"]),
            "simulated": bool(m["simulated"]),
        })  # fmt: skip
    return {
        "date": ist_today().isoformat(),
        "total": sum(i["count"] for i in items),
        "by_level": {lv: sum(i["count"] for i in items if i["level"] == lv)
                     for lv in ("emergency", "urgent", "unsure")},
        "rules": items,
        "simulated": any(i["simulated"] for i in items),
    }  # fmt: skip


async def _test_traffic(conn: AsyncConnection, start: datetime, end: datetime) -> dict[str, int]:
    today_start, today_end = day_bounds(ist_today())
    row = (
        (
            await conn.execute(
                text(
                    "SELECT count(*) FILTER (WHERE created_at >= :s AND created_at < :e) "
                    "AS in_window, "
                    "count(*) FILTER (WHERE created_at >= :ts AND created_at < :te) AS today "
                    "FROM app.intake_sessions WHERE is_test"
                ),
                {"s": start, "e": end, "ts": today_start, "te": today_end},
            )
        )
        .mappings()
        .one()
    )
    return {"window": int(row["in_window"]), "today": int(row["today"])}


async def governance(
    conn: AsyncConnection, days: int = 7, today: date | None = None
) -> dict[str, Any]:
    dates, start, end = _window(days, today)
    refs = await reference_values(conn)
    history = reports.real_reports()
    latest = history[0] if history else None
    settings = await get_settings(conn)
    primary, fallback = configured_models()
    prompt_name, prompt_version = NEXT_STEP_PROMPT
    day_today = today or ist_today()
    waivers = load_waivers()
    return {
        "days": days,
        "from": dates[0].isoformat(),
        "to": dates[-1].isoformat(),
        "verdict": insights.exam_verdict(latest, waivers, day_today),
        "noshow_scorer": await scorer_status(conn),
        "cost": await _cost(conn, dates, start, end, refs.get("opd_fee_inr")),
        "quality": {
            "eval_history": [r.summary() for r in history[:EVAL_HISTORY]],
            "override": await override_rate(conn, dates, start, end),
            "cap_hit": await _rate(
                conn,
                "SELECT count(*) AS total, count(*) FILTER (WHERE m.cap_hit) AS hits, "
                "coalesce(bool_or(s.simulated), false) AS simulated "
                "FROM app.ai_session_metrics m JOIN app.intake_sessions s ON s.id = m.session_id "
                f"WHERE {REAL} AND s.created_at >= :s AND s.created_at < :e",
                start,
                end,
            ),
            "unsure": await _rate(
                conn,
                "SELECT count(*) AS total, count(*) FILTER (WHERE EXISTS (SELECT 1 FROM "
                "app.red_flag_events e WHERE e.session_id = s.id AND e.rule_id = "
                f"'{UNSURE_SIGN_ID}')) AS hits, coalesce(bool_or(s.simulated), false) AS simulated "
                f"FROM app.intake_sessions s WHERE {REAL} AND s.created_at >= :s "
                "AND s.created_at < :e AND EXISTS (SELECT 1 FROM app.intake_turns t "
                "WHERE t.session_id = s.id AND t.question_id = 'danger_screen')",
                start,
                end,
            ),
        },
        "safety": {
            "red_flags_today": await _red_flags_today(conn),
            "recall_gate": _gate_value(latest, "Red-flag recall"),
        },
        "change": {
            "prompt_version": f"{prompt_name}.v{prompt_version}",
            "rules_version": str(load_rules().version),
            "bank_version": str(load_bank().version),
            "models": {"primary": primary, "fallback": fallback, "first": settings["active_model"]},
            "kill_switch": settings["kill_switch"],
            "last_changes": settings["last_changes"],
            "last_eval": latest.summary() | {"gates": None} if latest else None,
            "waivers": [
                {
                    "id": w.id,
                    "gate": w.gate,
                    "scope": w.scope,
                    "owner": w.owner,
                    "expires": w.expires.isoformat(),
                }
                for w in waivers
                if w.active(day_today)
            ],
        },  # fmt: skip
        "test_traffic": await _test_traffic(conn, start, end),
    }
