"""Admin settings (T12 Part B): kill switch and model switch. Admin only; every change is
audited with the before and after values and a required reason (app/manager/settings.py)."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.roles import Actor, require_roles
from app.manager import settings
from app.manager.settings import SettingsError

router = APIRouter(prefix="/api/admin", tags=["admin"])
Admin = Annotated[Actor, Depends(require_roles("admin"))]


def _engine(request: Request) -> AsyncEngine:
    return cast(AsyncEngine, request.app.state.engine)


class KillSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool
    reason: str = Field(min_length=3, max_length=300)


class ModelSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(min_length=3, max_length=80)
    reason: str = Field(min_length=3, max_length=300)


@router.get("/settings")
async def get_settings(request: Request, _actor: Admin) -> dict[str, Any]:
    async with _engine(request).connect() as conn:
        return await settings.get_settings(conn)


@router.post("/kill-switch")
async def kill_switch(request: Request, body: KillSwitch, actor: Admin) -> dict[str, Any]:
    try:
        async with _engine(request).begin() as conn:
            return await settings.set_kill_switch(conn, actor, body.on, body.reason.strip())
    except SettingsError as exc:
        raise HTTPException(exc.status, exc.message) from exc


@router.post("/model")
async def model(request: Request, body: ModelSwitch, actor: Admin) -> dict[str, Any]:
    try:
        async with _engine(request).begin() as conn:
            return await settings.set_model(conn, actor, body.model, body.reason.strip())
    except SettingsError as exc:
        raise HTTPException(exc.status, exc.message) from exc
