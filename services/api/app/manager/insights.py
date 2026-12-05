"""Plain-English meaning for the manager console numbers (T12 step 2c).

Each function turns data the console already reads (database tables, the latest eval report,
the waiver list, the no-show scorer state) into a short verdict a manager can act on. Nothing
here is typed by hand: every count comes from a query or a report file, and test traffic
(`intake_sessions.is_test`) is left out as everywhere else on the console.
"""

from __future__ import annotations

from datetime import date, datetime
from statistics import fmean
from typing import Any, Final, Literal

import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.evals.waivers import Waiver
from app.manager.reports import EvalReport
from app.questions.bank import REPO_ROOT
from app.staff.console import LIVE_STATUSES, day_bounds, ist_today

Status = Literal["improving", "stable", "attention"]

RECENT_DAYS: Final[int] = 3  # the last 3 days of the trend ...
MIN_EARLIER_DAYS: Final[int] = 2  # ... against at least 2 days before them
STABLE_BAND: Final[float] = 0.10  # within 10% counts as stable
LONG_WAIT_MINUTES: Final[int] = 30
LAST_DECISIONS: Final[int] = 20
GOOD_SCORE: Final[int] = 4  # a rating of 4 or 5
# Safety gates are the ones that can never be waived plus the false-alarm gate (CLAUDE.md §8).
SAFETY_GATE_KEYS: Final[tuple[str, ...]] = (
    "red_flag_recall",
    "red_flag_false_alarm",
    "summary_faithfulness",
)
THRESHOLDS: Final = REPO_ROOT / "evals" / "thresholds.yaml"


def trend_status(trend: list[dict[str, Any]], lower_is_better: bool) -> Status | None:
    """Improving, stable or needs attention: the mean of the last 3 days with data against the
    mean of the days before them. Within 10% is stable. None when there are too few days."""
    values = [float(p["value"]) for p in trend if p["value"] is not None]
    if len(values) < RECENT_DAYS + MIN_EARLIER_DAYS:
        return None
    earlier = fmean(values[:-RECENT_DAYS])
    recent = fmean(values[-RECENT_DAYS:])
    if earlier == 0:
        change = 0.0 if recent == 0 else (1.0 if recent > 0 else -1.0)
    else:
        change = (recent - earlier) / abs(earlier)
    if abs(change) <= STABLE_BAND:
        return "stable"
    better = change < 0 if lower_is_better else change > 0
    return "improving" if better else "attention"


def safety_gate_labels() -> list[str]:
    with THRESHOLDS.open(encoding="utf-8") as fh:
        spec = yaml.safe_load(fh)
    return [str(spec[k].get("label", k)) for k in SAFETY_GATE_KEYS if k in spec]


def exam_verdict(report: EvalReport | None, waivers: list[Waiver], today: date) -> dict[str, Any]:
    """One line about the latest eval run ("exam"): were the safety gates met, how many other
    gates passed, how many are waived and until when, and which failed. From the report file and
    the active waivers only."""
    if report is None:
        return {"available": False}
    safety = set(safety_gate_labels())
    rows = report.gates
    safety_rows = [g for g in rows if g.label in safety]
    other = [g for g in rows if g.label not in safety]
    active = {w.id: w for w in waivers if w.active(today)}
    waived = [g for g in other if g.result == "waived"]
    until = [active[g.waiver].expires for g in waived if g.waiver in active]
    return {
        "available": True,
        "report": report.name,
        "date": report.date[:10],
        "passed": report.passed,
        "safety_total": len(safety_rows),
        "safety_met": sum(1 for g in safety_rows if g.result == "passed"),
        "safety_failed": [g.label for g in safety_rows if g.result != "passed"],
        "other_total": len(other),
        "other_met": sum(1 for g in other if g.result == "passed"),
        "waived": len(waived),
        "waived_until": min(until).isoformat() if until else None,
        "failed": [g.label for g in other if g.result == "failed"],
    }


async def _one(conn: AsyncConnection, sql: str, params: dict[str, Any]) -> dict[str, Any]:
    return dict((await conn.execute(text(sql), params)).mappings().one())


async def kpi_details(conn: AsyncConnection, start: datetime, end: datetime) -> dict[str, Any]:
    """The "so what" counts under each KPI card, over the same window as the cards."""
    wait = await _one(
        conn,
        "SELECT count(*) AS n, count(*) FILTER (WHERE s.called_in_at - s.created_at > "
        "make_interval(mins => :m)) AS over FROM app.intake_sessions s WHERE NOT s.is_test "
        "AND s.called_in_at >= :s AND s.called_in_at < :e",
        {"s": start, "e": end, "m": LONG_WAIT_MINUTES},
    )
    noshow = await _one(
        conn,
        "SELECT count(*) AS n, count(*) FILTER (WHERE a.status = 'no_show') AS missed "
        "FROM his.appointments a JOIN app.intake_sessions s ON s.slot_id = a.slot_id "
        "WHERE NOT s.is_test AND a.status IN ('no_show', 'arrived', 'completed') "
        "AND a.slot_start >= :s AND a.slot_start < :e "
        "AND a.slot_start < now() - interval '30 minutes'",
        {"s": start, "e": end},
    )
    moved = await _one(
        conn,
        "SELECT count(*) AS n, count(*) FILTER (WHERE final_target <> suggested_target) AS moved "
        "FROM (SELECT final_target, suggested_target FROM app.intake_sessions WHERE NOT is_test "
        "AND final_target IS NOT NULL AND suggested_target IS NOT NULL AND created_at < :e "
        "ORDER BY created_at DESC LIMIT :lim) last_decided",
        {"e": end, "lim": LAST_DECISIONS},
    )
    ratings = await _one(
        conn,
        "SELECT count(*) AS n, count(*) FILTER (WHERE score >= :g) AS good "
        "FROM app.staff_feedback WHERE at >= :s AND at < :e",
        {"s": start, "e": end, "g": GOOD_SCORE},
    )
    return {
        "wait": {"over": int(wait["over"]), "of": int(wait["n"]), "minutes": LONG_WAIT_MINUTES},
        "no_show": {"missed": int(noshow["missed"]), "of": int(noshow["n"])},
        "allocation": {"moved": int(moved["moved"]), "of": int(moved["n"])},
        "satisfaction": {"good": int(ratings["good"]), "of": int(ratings["n"]),
                         "score": GOOD_SCORE},
    }  # fmt: skip


async def alert_summary(conn: AsyncConnection, start: datetime, end: datetime) -> dict[str, Any]:
    """Alerts open now (the same rule as the front desk's active list: today's live sessions,
    not resolved, not a false alarm) and the average minutes from alert to "staff on the way"
    over the window."""
    today_start, today_end = day_bounds(ist_today())
    open_now = await _one(
        conn,
        "SELECT count(*) AS n, coalesce(bool_or(s.simulated), false) AS simulated "
        "FROM app.red_flag_events e "
        "JOIN app.intake_sessions s ON s.id = e.session_id WHERE NOT s.is_test "
        "AND s.status = ANY(:st) AND s.created_at >= :a AND s.created_at < :b "
        "AND NOT e.false_alarm AND e.resolved_at IS NULL",
        {"st": list(LIVE_STATUSES), "a": today_start, "b": today_end},
    )
    row = await _one(
        conn,
        "SELECT avg(extract(epoch FROM e.acknowledged_at - e.alerted_at) / 60) AS minutes, "
        "count(e.acknowledged_at) AS n, coalesce(bool_or(s.simulated), false) AS simulated "
        "FROM app.red_flag_events e JOIN app.intake_sessions s ON s.id = e.session_id "
        "WHERE NOT s.is_test AND NOT e.false_alarm AND e.acknowledged_at IS NOT NULL "
        "AND e.alerted_at >= :s AND e.alerted_at < :e",
        {"s": start, "e": end},
    )
    minutes = row["minutes"]
    return {
        "open_now": int(open_now["n"]),
        "open_simulated": bool(open_now["simulated"]),
        "avg_ack_minutes": None if minutes is None else round(float(minutes), 1),
        "acknowledged": int(row["n"]),
        "simulated": bool(row["simulated"]),
    }
