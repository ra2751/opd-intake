"""Manager endpoints: no-show risk (T10). Roles: manager, admin."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.roles import Actor, require_roles
from app.ml import store
from app.ml.score import tomorrow
from app.questions.bank import load_bank

router = APIRouter(prefix="/api/manager", tags=["manager"])
Manager = Annotated[Actor, Depends(require_roles("manager", "admin"))]
NAMES: dict[str, str] = dict(load_bank().targets)


def _engine(request: Request) -> AsyncEngine:
    return cast(AsyncEngine, request.app.state.engine)


@router.get("/noshow/high-risk")
async def high_risk(
    request: Request, _actor: Manager, day: Annotated[date | None, Query(alias="date")] = None
) -> dict[str, Any]:
    """High-risk appointments for a day (default tomorrow), with top-3 reasons and a reminder
    suggestion. Reads stored scores; POST /noshow/score scores the day first."""
    async with _engine(request).connect() as conn:
        found = await store.high_risk_appointments(conn, day or tomorrow())
    for item in found["high_risk"]:
        item["target_name"] = NAMES.get(item["target"], item["target"])
    return found


@router.post("/noshow/score")
async def score(
    request: Request, actor: Manager, day: Annotated[date | None, Query(alias="date")] = None
) -> dict[str, Any]:
    """Score the day's booked appointments with the active scorer (audited)."""
    target = day or tomorrow()
    async with _engine(request).begin() as conn:
        scorer = await store.active_scorer(conn)
        count = await store.score_day(conn, target, scorer, actor.id, actor.role)
    return {"date": target.isoformat(), "scored": count, "version": scorer.version}
