"""Supabase Auth access tokens: verify the signature with the project's public keys (JWKS).

Supabase signs access tokens with an asymmetric key (ES256 here); the public keys are published at
<SUPABASE_URL>/auth/v1/.well-known/jwks.json, so the API needs no shared secret. A staff role is
read from `app_metadata.role`, which only the Supabase secret key can set (app/auth/demo_users.py),
so a user cannot give themselves a role. Supabase's own `role` claim ("authenticated") is not ours.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Final, cast

import httpx
import jwt

from app.auth.roles import ROLES, Actor, Role
from app.config import read_env

AUDIENCE: Final[str] = "authenticated"
ALGORITHMS: Final[list[str]] = ["ES256", "RS256"]
JWKS_TTL_SECONDS: Final[float] = 600.0
LEEWAY_SECONDS: Final[int] = 30


class TokenError(Exception):
    """The token is missing, expired, forged, or carries no staff role."""


@dataclass
class TokenVerifier:
    issuer: str
    jwks_url: str | None = None
    jwks: dict[str, Any] | None = None  # fixed keys (tests); otherwise fetched and cached
    transport: httpx.AsyncBaseTransport | None = None
    _keys: dict[str, Any] = field(default_factory=dict)
    _fetched_at: float = 0.0

    @classmethod
    def for_supabase(cls, supabase_url: str) -> TokenVerifier:
        base = supabase_url.rstrip("/")
        return cls(issuer=f"{base}/auth/v1", jwks_url=f"{base}/auth/v1/.well-known/jwks.json")

    async def _load(self, force: bool = False) -> dict[str, Any]:
        if self.jwks is not None:
            data = self.jwks
        elif force or not self._keys or time.monotonic() - self._fetched_at > JWKS_TTL_SECONDS:
            if self.jwks_url is None:
                raise TokenError("no signing keys configured")
            try:
                async with httpx.AsyncClient(transport=self.transport, timeout=5.0) as client:
                    response = await client.get(self.jwks_url)
                    response.raise_for_status()
                    data = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise TokenError("signing keys unavailable") from exc
            self._fetched_at = time.monotonic()
        else:
            return self._keys
        self._keys = {str(k.get("kid")): jwt.PyJWK(k) for k in data.get("keys", [])}
        return self._keys

    async def verify(self, token: str) -> Actor:
        try:
            kid = str(jwt.get_unverified_header(token).get("kid"))
        except jwt.PyJWTError as exc:
            raise TokenError("not a token") from exc
        keys = await self._load()
        if kid not in keys:  # keys may have rotated: fetch once more
            keys = await self._load(force=True)
        key = keys.get(kid)
        if key is None:
            raise TokenError("unknown signing key")
        try:
            claims = jwt.decode(
                token,
                key=key,
                algorithms=ALGORITHMS,
                audience=AUDIENCE,
                issuer=self.issuer,
                leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "sub", "iss", "aud"]},
            )
        except jwt.PyJWTError as exc:
            raise TokenError(type(exc).__name__) from exc
        meta = claims.get("app_metadata") or {}
        role = meta.get("role")
        if role not in ROLES:
            raise TokenError("no staff role")
        clinic = meta.get("clinic")
        return Actor(
            str(claims["sub"]),
            cast(Role, role),
            claims.get("email"),
            clinic=str(clinic) if isinstance(clinic, str) else None,
        )


def verifier_from_env() -> TokenVerifier | None:
    url = read_env("SUPABASE_URL")
    return TokenVerifier.for_supabase(url) if url else None
