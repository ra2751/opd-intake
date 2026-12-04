"""Admin settings: the kill switch and the model switch (T12 Part B). Admin only, audited.

- Kill switch on: the kiosk stops calling the AI and uses the fixed questionnaire; staff see
  "AI was not used (simple questions)" on each such patient. Red-flag checks are code and keep
  running either way.
- Model switch: which of the two configured models the gateway tries first (the other stays
  the fallback). Only those two are allowed, so a switch never needs a new key or provider.
Every change writes app.audit_log with the before and after values and the admin's reason.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.roles import Actor
from app.config import configured_models
from app.learning.queue import audit


class SettingsError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


async def _current(conn: AsyncConnection) -> dict[str, Any]:
    row = (
        (
            await conn.execute(
                text("SELECT kill_switch, active_model FROM app.settings WHERE id = 1")
            )
        )
        .mappings()
        .one()
    )
    return {"kill_switch": bool(row["kill_switch"]), "active_model": str(row["active_model"])}


async def last_changes(conn: AsyncConnection) -> dict[str, dict[str, Any] | None]:
    """The latest kill-switch and model-switch audit rows: who, when, what and why."""
    out: dict[str, dict[str, Any] | None] = {}
    for action in ("kill_switch", "model_switch"):
        row = (
            (
                await conn.execute(
                    text(
                        "SELECT at, actor_id, role, before, after FROM app.audit_log "
                        "WHERE action = :a ORDER BY at DESC, id DESC LIMIT 1"
                    ),
                    {"a": action},
                )
            )
            .mappings()
            .first()
        )
        out[action] = (
            {
                "at": row["at"].isoformat(),
                "by": row["actor_id"],
                "role": row["role"],
                "before": row["before"],
                "after": row["after"],
            }
            if row
            else None
        )
    return out


def model_options() -> list[dict[str, str]]:
    primary, fallback = configured_models()
    return [
        {"model": primary, "role": "primary (pinned)"},
        {"model": fallback, "role": "fallback (pinned)"},
    ]


def first_model(active: str) -> str:
    """The model the gateway tries first: the stored choice if it is configured, else primary."""
    primary, fallback = configured_models()
    return active if active in (primary, fallback) else primary


async def get_settings(conn: AsyncConnection) -> dict[str, Any]:
    current = await _current(conn)
    return {
        "kill_switch": current["kill_switch"],
        "active_model": first_model(current["active_model"]),
        "models": model_options(),
        "last_changes": await last_changes(conn),
    }


async def set_kill_switch(
    conn: AsyncConnection, actor: Actor, on: bool, reason: str
) -> dict[str, Any]:
    before = await _current(conn)
    if before["kill_switch"] == on:
        raise SettingsError(409, f"the kill switch is already {'on' if on else 'off'}")
    await conn.execute(text("UPDATE app.settings SET kill_switch = :on WHERE id = 1"), {"on": on})
    await audit(
        conn, actor, "kill_switch", "settings", "1",
        {"kill_switch": before["kill_switch"]}, {"kill_switch": on, "reason": reason},
    )  # fmt: skip
    return await get_settings(conn)


async def set_model(conn: AsyncConnection, actor: Actor, model: str, reason: str) -> dict[str, Any]:
    allowed = [o["model"] for o in model_options()]
    if model not in allowed:
        raise SettingsError(422, f"model must be one of {allowed}")
    before = first_model((await _current(conn))["active_model"])
    if before == model:
        raise SettingsError(409, f"{model} is already first")
    await conn.execute(text("UPDATE app.settings SET active_model = :m WHERE id = 1"), {"m": model})
    await audit(
        conn, actor, "model_switch", "settings", "1",
        {"active_model": before}, {"active_model": model, "reason": reason},
    )  # fmt: skip
    return await get_settings(conn)
