"""Staff identity and role checks for the staff, doctor and manager APIs.

Real sign-in (Supabase Auth JWT) comes in T12. Until then every staff endpoint refuses access
(401) unless development headers are switched on: `create_app(dev_auth=True)` in tests, or
AUTH_DEV_HEADERS=true locally. Then the caller states itself with X-Actor-Id and X-Actor-Role.
Development headers are refused when the API targets Supabase, so they cannot reach a deployment.
T12 replaces `current_actor` with JWT verification; the role checks stay the same.
"""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Final, Literal, cast, get_args

from fastapi import Header, HTTPException, Request

from app.config import read_env
from app.db.target import SUPABASE, resolve_runtime_target

Role = Literal["front_desk", "doctor", "manager", "admin"]
ROLES: Final[frozenset[str]] = frozenset(get_args(Role))


@dataclass(frozen=True)
class Actor:
    id: str
    role: Role


def dev_auth_enabled(request: Request) -> bool:
    if cast(bool, getattr(request.app.state, "dev_auth", False)):
        return True
    if (read_env("AUTH_DEV_HEADERS") or "").lower() != "true":
        return False
    return resolve_runtime_target(os.environ.get("DB_TARGET")) != SUPABASE


async def current_actor(
    request: Request,
    actor_id: Annotated[str | None, Header(alias="X-Actor-Id", max_length=64)] = None,
    actor_role: Annotated[str | None, Header(alias="X-Actor-Role", max_length=32)] = None,
) -> Actor:
    if not dev_auth_enabled(request):
        raise HTTPException(401, "Staff sign-in is required.")
    if not actor_id or actor_role not in ROLES:
        raise HTTPException(401, "Staff sign-in is required.")
    return Actor(actor_id, cast(Role, actor_role))


def require_roles(*roles: Role) -> Callable[..., Awaitable[Actor]]:
    allowed = frozenset(roles)

    async def check(
        request: Request,
        actor_id: Annotated[str | None, Header(alias="X-Actor-Id", max_length=64)] = None,
        actor_role: Annotated[str | None, Header(alias="X-Actor-Role", max_length=32)] = None,
    ) -> Actor:
        actor = await current_actor(request, actor_id, actor_role)
        if actor.role not in allowed:
            raise HTTPException(403, "Your role cannot do this.")
        return actor

    return check
