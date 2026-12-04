"""Manager console data (T12 Part B): OPD KPIs, the AI Governance tab, staff feedback, and the
reports it links to. Roles: manager, admin (staff feedback: every staff role).

Every number comes from a database table or an eval report; test traffic is left out except
for its own count (app/manager/metrics.py).
"""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.roles import Actor, require_roles
from app.manager import metrics, reports
from app.manager.feedback import record_feedback

router = APIRouter(tags=["governance"])
Manager = Annotated[Actor, Depends(require_roles("manager", "admin"))]
AnyStaff = Annotated[Actor, Depends(require_roles("front_desk", "doctor", "manager", "admin"))]
Days = Annotated[int, Query(ge=1, le=31)]


def _engine(request: Request) -> AsyncEngine:
    return cast(AsyncEngine, request.app.state.engine)


class StaffFeedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    score: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=300)


@router.get("/api/manager/kpis")
async def kpis(request: Request, _actor: Manager, days: Days = 7) -> dict[str, Any]:
    async with _engine(request).connect() as conn:
        return await metrics.kpis(conn, days)


@router.get("/api/governance/metrics")
async def governance(request: Request, _actor: Manager, days: Days = 7) -> dict[str, Any]:
    async with _engine(request).connect() as conn:
        return await metrics.governance(conn, days)


@router.post("/api/staff/feedback", status_code=201)
async def staff_feedback(request: Request, body: StaffFeedback, actor: AnyStaff) -> dict[str, Any]:
    async with _engine(request).begin() as conn:
        return await record_feedback(conn, actor, body.score, body.comment)


@router.get("/api/governance/reports/eval")
async def latest_eval_report(_actor: Manager) -> dict[str, Any]:
    """The newest real-provider eval report (markdown) and its gate table."""
    found = reports.real_reports()
    if not found:
        raise HTTPException(404, "no real-provider eval report found in evals/reports")
    latest = found[0]
    return latest.summary() | {"markdown": reports.report_text(latest.name)}


@router.get("/api/governance/reports/model-card")
async def model_card(_actor: Manager) -> dict[str, Any]:
    text = reports.model_card_text()
    if text is None:
        raise HTTPException(404, "docs/model_card_noshow.md not found")
    return {"name": "model_card_noshow.md", "markdown": text}
