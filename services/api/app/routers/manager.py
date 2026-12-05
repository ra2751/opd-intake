"""Manager endpoints: no-show risk (T10). Scoring: manager, admin. The high-risk list and its
"Done" tick (T12 step 2c): also the front desk, who make the reminder calls."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.roles import Actor, require_roles
from app.manager.contacts import ContactError, contacts_for, set_contacted
from app.ml import store
from app.ml.score import tomorrow
from app.questions.bank import load_bank

router = APIRouter(prefix="/api/manager", tags=["manager"])
Manager = Annotated[Actor, Depends(require_roles("manager", "admin"))]
Contacter = Annotated[Actor, Depends(require_roles("front_desk", "manager", "admin"))]
NAMES: dict[str, str] = dict(load_bank().targets)


def _engine(request: Request) -> AsyncEngine:
    return cast(AsyncEngine, request.app.state.engine)


@router.get("/noshow/high-risk")
async def high_risk(
    request: Request, _actor: Contacter, day: Annotated[date | None, Query(alias="date")] = None
) -> dict[str, Any]:
    """High-risk appointments for a day (default tomorrow), with top-3 reasons and a reminder
    suggestion. Reads stored scores; POST /noshow/score scores the day first."""
    async with _engine(request).connect() as conn:
        found = await store.high_risk_appointments(conn, day or tomorrow())
        done = await contacts_for(conn, [str(i["appointment_id"]) for i in found["high_risk"]])
    for item in found["high_risk"]:
        item["target_name"] = NAMES.get(item["target"], item["target"])
        item["contacted"] = done.get(str(item["appointment_id"]))
    found["contacted"] = sum(1 for i in found["high_risk"] if i["contacted"])
    return found


class ContactedBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    done: bool


@router.post("/noshow/{appointment_id}/contacted")
async def contacted(
    request: Request, actor: Contacter, appointment_id: UUID, body: ContactedBody
) -> dict[str, Any]:
    """Tick (or untick) "Done" for a high-risk appointment: the patient was contacted. Audited
    (`noshow_contacted`). Never changes the appointment or its risk score."""
    try:
        async with _engine(request).begin() as conn:
            return await set_contacted(conn, actor, appointment_id, body.done)
    except ContactError as exc:
        raise HTTPException(exc.status, exc.message) from exc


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
