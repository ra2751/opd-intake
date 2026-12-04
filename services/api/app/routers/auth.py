"""Staff sign-in (T12). Patients never sign in: the kiosk has its own session token.

The API signs in to Supabase Auth on the staff member's behalf (email + password grant) and
hands the access token back; every later staff call sends it as `Authorization: Bearer`. Doing it
here keeps the Supabase settings in one place and the demo passwords out of the browser bundle.

Demo mode (DEMO_MODE=true; off unless set, and never set in production) adds one-tap "sign in as"
buttons for the four demo accounts. Their passwords come from .env (DEMO_PASSWORD_<ROLE>), never
from code.
"""

from __future__ import annotations

from typing import Annotated, Any, Final, cast

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.auth.roles import Actor, Role, current_actor
from app.auth.tokens import TokenError, TokenVerifier
from app.config import read_env

router = APIRouter(prefix="/api/auth", tags=["auth"])

DEMO_DOMAIN: Final[str] = "demo-hospital.test"
DEMO_EMAILS: Final[dict[Role, str]] = {
    "front_desk": f"frontdesk@{DEMO_DOMAIN}",
    "doctor": f"doctor@{DEMO_DOMAIN}",
    "manager": f"manager@{DEMO_DOMAIN}",
    "admin": f"admin@{DEMO_DOMAIN}",
}
# The demo doctor's own clinic (app_metadata.clinic): the doctor page shows only this queue.
DEMO_DOCTOR_CLINIC: Final[str] = "ORTHO"
NOT_RIGHT: Final[str] = "That email or password is not right."
UNAVAILABLE: Final[str] = "Sign-in is not available right now. Please try again shortly."


def demo_mode() -> bool:
    return (read_env("DEMO_MODE") or "").lower() == "true"


def demo_password(role: Role) -> str | None:
    return read_env(f"DEMO_PASSWORD_{role.upper()}")


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=200)


class DemoLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role


def _user(actor: Actor) -> dict[str, Any]:
    return {"id": actor.id, "role": actor.role, "email": actor.email, "clinic": actor.clinic}


async def _sign_in(request: Request, email: str, password: str) -> dict[str, Any]:
    url, key = read_env("SUPABASE_URL"), read_env("SUPABASE_PUBLISHABLE_KEY")
    verifier = cast(TokenVerifier | None, getattr(request.app.state, "verifier", None))
    if not url or not key or verifier is None:
        raise HTTPException(503, UNAVAILABLE)
    transport = cast(httpx.AsyncBaseTransport | None, request.app.state.auth_transport)
    try:
        async with httpx.AsyncClient(transport=transport, timeout=10.0) as client:
            response = await client.post(
                f"{url.rstrip('/')}/auth/v1/token",
                params={"grant_type": "password"},
                headers={"apikey": key},
                json={"email": email, "password": password},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(503, UNAVAILABLE) from exc
    if response.status_code in (400, 401, 422):
        raise HTTPException(401, NOT_RIGHT)
    if response.status_code != 200:
        raise HTTPException(503, UNAVAILABLE)
    body = response.json()
    token = str(body.get("access_token") or "")
    try:
        actor = await verifier.verify(token)
    except TokenError as exc:
        raise HTTPException(403, "This account has no staff role.") from exc
    return {
        "access_token": token,
        "expires_in": int(body.get("expires_in") or 3600),
        "user": _user(actor),
    }


@router.get("/config")
async def config() -> dict[str, Any]:
    """What the sign-in page may show. No secrets."""
    demo = demo_mode()
    return {
        "demo_mode": demo,
        "demo_roles": [r for r in DEMO_EMAILS if demo_password(r)] if demo else [],
    }


@router.post("/login")
async def login(request: Request, body: Login) -> dict[str, Any]:
    return await _sign_in(request, body.email.strip().lower(), body.password)


@router.post("/demo-login")
async def demo_login(request: Request, body: DemoLogin) -> dict[str, Any]:
    if not demo_mode():
        raise HTTPException(404, "Not found.")
    password = demo_password(body.role)
    if not password:
        raise HTTPException(503, "This demo account is not set up.")
    return await _sign_in(request, DEMO_EMAILS[body.role], password)


@router.get("/me")
async def me(actor: Annotated[Actor, Depends(current_actor)]) -> dict[str, Any]:
    return _user(actor)
