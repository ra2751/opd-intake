"""Create or update the four demo staff accounts in Supabase Auth (T12).

    cd services/api && uv run python -m app.auth.demo_users

Accounts: frontdesk / doctor / manager / admin @demo-hospital.test. Each gets its role in
`app_metadata.role`, which only the secret key can set. Passwords come from .env
(DEMO_PASSWORD_FRONT_DESK, _DOCTOR, _MANAGER, _ADMIN), never from code, and are never printed.
Needs SUPABASE_URL and SUPABASE_SECRET_KEY. This touches Supabase Auth users only: no database
rows, no seed data. Running it again resets the passwords and roles to what .env says.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

import httpx

from app.auth.roles import Role
from app.config import read_env
from app.routers.auth import DEMO_DOCTOR_CLINIC, DEMO_EMAILS, demo_password


def _headers(secret: str) -> dict[str, str]:
    headers = {"apikey": secret}
    if secret.startswith("eyJ"):  # a legacy service-role JWT also goes in Authorization
        headers["Authorization"] = f"Bearer {secret}"
    return headers


async def _find(client: httpx.AsyncClient, email: str) -> dict[str, Any] | None:
    page = 1
    while True:
        response = await client.get("/admin/users", params={"page": page, "per_page": 200})
        response.raise_for_status()
        users = response.json().get("users", [])
        for user in users:
            if str(user.get("email", "")).lower() == email:
                return dict(user)
        if len(users) < 200:
            return None
        page += 1


async def ensure_demo_users(
    url: str, secret: str, passwords: dict[Role, str], transport: httpx.AsyncBaseTransport | None
) -> list[str]:
    done: list[str] = []
    async with httpx.AsyncClient(
        base_url=f"{url.rstrip('/')}/auth/v1",
        headers=_headers(secret),
        transport=transport,
        timeout=15.0,
    ) as client:
        for role, password in passwords.items():
            email = DEMO_EMAILS[role]
            meta: dict[str, str] = {"role": role}
            if role == "doctor":
                meta["clinic"] = DEMO_DOCTOR_CLINIC
            body = {"password": password, "app_metadata": meta, "email_confirm": True}
            existing = await _find(client, email)
            if existing is None:
                response = await client.post("/admin/users", json={"email": email, **body})
                action = "created"
            else:
                response = await client.put(f"/admin/users/{existing['id']}", json=body)
                action = "updated"
            if response.status_code >= 400:
                raise RuntimeError(f"{email}: Supabase answered {response.status_code}")
            done.append(f"{email} ({role}) {action}")
    return done


def main() -> int:
    url, secret = read_env("SUPABASE_URL"), read_env("SUPABASE_SECRET_KEY")
    passwords = {r: p for r in DEMO_EMAILS if (p := demo_password(r))}
    missing = [n for n, v in (("SUPABASE_URL", url), ("SUPABASE_SECRET_KEY", secret)) if not v]
    missing += [f"DEMO_PASSWORD_{r.upper()}" for r in DEMO_EMAILS if r not in passwords]
    if missing or not url or not secret:
        print("MISSING in .env: " + ", ".join(missing))
        return 2
    for line in asyncio.run(ensure_demo_users(url, secret, passwords, None)):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
