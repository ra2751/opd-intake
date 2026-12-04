"""Staff identity and role checks for the staff, doctor and manager APIs.

Staff sign in with Supabase Auth (T12). Every staff call carries `Authorization: Bearer <access
token>`; app/auth/tokens.py checks it with Supabase's public keys and reads the role from
`app_metadata.role`. Patients never sign in: the kiosk uses its own session token.

Development headers stay for tests and local scripts only: `create_app(dev_auth=True)` in tests,
or AUTH_DEV_HEADERS=true locally. Then the caller states itself with X-Actor-Id and X-Actor-Role
(and a doctor's clinic with X-Actor-Clinic).
They are refused when the API targets Supabase, so they cannot reach a deployment.
"""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Final, Literal, cast, get_args

from fastapi import Header, HTTPException, Request

from app.config import read_env
from app.db.target import SUPABASE, resolve_runtime_target

if TYPE_CHECKING:
    from app.auth.tokens import TokenVerifier

Role = Literal["front_desk", "doctor", "manager", "admin"]
ROLES: Final[frozenset[str]] = frozenset(get_args(Role))
SIGN_IN_REQUIRED: Final[str] = "Staff sign-in is required."
SIGN_IN_AGAIN: Final[str] = "Your sign-in has expired or is not valid. Please sign in again."


@dataclass(frozen=True)
class Actor:
    id: str
    role: Role
    email: str | None = None
    clinic: str | None = None  # a doctor's own clinic (app_metadata.clinic), e.g. "ORTHO"


def dev_auth_enabled(request: Request) -> bool:
    if cast(bool, getattr(request.app.state, "dev_auth", False)):
        return True
    if (read_env("AUTH_DEV_HEADERS") or "").lower() != "true":
        return False
    return resolve_runtime_target(os.environ.get("DB_TARGET")) != SUPABASE


async def current_actor(
    request: Request,
    authorization: Annotated[str | None, Header(max_length=4096)] = None,
    actor_id: Annotated[str | None, Header(alias="X-Actor-Id", max_length=64)] = None,
    actor_role: Annotated[str | None, Header(alias="X-Actor-Role", max_length=32)] = None,
    actor_clinic: Annotated[str | None, Header(alias="X-Actor-Clinic", max_length=32)] = None,
) -> Actor:
    if authorization:
        from app.auth.tokens import TokenError

        scheme, _, token = authorization.partition(" ")
        verifier = cast("TokenVerifier | None", getattr(request.app.state, "verifier", None))
        if scheme.lower() != "bearer" or not token or verifier is None:
            raise HTTPException(401, SIGN_IN_AGAIN)
        try:
            return await verifier.verify(token.strip())
        except TokenError as exc:
            raise HTTPException(401, SIGN_IN_AGAIN) from exc
    if not dev_auth_enabled(request):
        raise HTTPException(401, SIGN_IN_REQUIRED)
    if not actor_id or actor_role not in ROLES:
        raise HTTPException(401, SIGN_IN_REQUIRED)
    return Actor(actor_id, cast(Role, actor_role), clinic=actor_clinic)


def require_roles(*roles: Role) -> Callable[..., Awaitable[Actor]]:
    allowed = frozenset(roles)

    async def check(
        request: Request,
        authorization: Annotated[str | None, Header(max_length=4096)] = None,
        actor_id: Annotated[str | None, Header(alias="X-Actor-Id", max_length=64)] = None,
        actor_role: Annotated[str | None, Header(alias="X-Actor-Role", max_length=32)] = None,
        actor_clinic: Annotated[str | None, Header(alias="X-Actor-Clinic", max_length=32)] = None,
    ) -> Actor:
        actor = await current_actor(request, authorization, actor_id, actor_role, actor_clinic)
        if actor.role not in allowed:
            raise HTTPException(403, "Your role cannot do this.")
        return actor

    return check
