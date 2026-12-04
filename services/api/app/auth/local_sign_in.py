"""A local stand-in for Supabase Auth, for the devserver only (`--local-sign-in`).

It lets the staff pages be tried on a laptop before the demo accounts exist in Supabase. It
answers the same password grant the API sends to Supabase, for the four demo emails only, and
signs ES256 tokens with a key made fresh in memory each run (never written anywhere). The API
checks those tokens with the same TokenVerifier code as real ones, so role guards, audit and
every staff endpoint run unchanged. The demo passwords are random per run and live only in this
process's environment. Never used by `app.main` itself, so it cannot reach production.
"""

from __future__ import annotations

import json
import os
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Final

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from app.auth.tokens import TokenVerifier
from app.routers.auth import DEMO_DOCTOR_CLINIC, DEMO_EMAILS

ISSUER: Final[str] = "http://local-sign-in.invalid/auth/v1"
KID: Final[str] = "local-1"
LIFETIME_SECONDS: Final[int] = 3600


@dataclass
class LocalSignIn:
    key: ec.EllipticCurvePrivateKey = field(
        default_factory=lambda: ec.generate_private_key(ec.SECP256R1())
    )
    passwords: dict[str, str] = field(
        default_factory=lambda: {r: secrets.token_urlsafe(16) for r in DEMO_EMAILS}
    )
    ids: dict[str, str] = field(default_factory=lambda: {r: str(uuid.uuid4()) for r in DEMO_EMAILS})

    def verifier(self) -> TokenVerifier:
        public = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(self.key.public_key()))
        return TokenVerifier(
            issuer=ISSUER, jwks={"keys": [public | {"kid": KID, "alg": "ES256", "use": "sig"}]}
        )

    def token(self, role: str) -> str:
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": "authenticated",
            "sub": self.ids[role],
            "email": DEMO_EMAILS[role],  # type: ignore[index]
            "iat": now,
            "exp": now + LIFETIME_SECONDS,
            "app_metadata": {"role": role}
            | ({"clinic": DEMO_DOCTOR_CLINIC} if role == "doctor" else {}),
        }
        return jwt.encode(claims, self.key, algorithm="ES256", headers={"kid": KID})

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.method != "POST" or not request.url.path.endswith("/auth/v1/token"):
            return httpx.Response(404)
        body: dict[str, Any] = json.loads(request.content or b"{}")
        role = next((r for r, e in DEMO_EMAILS.items() if e == body.get("email")), None)
        if role is None or not secrets.compare_digest(
            str(body.get("password", "")), self.passwords[role]
        ):
            return httpx.Response(400, json={"error": "invalid_grant"})
        return httpx.Response(
            200, json={"access_token": self.token(role), "expires_in": LIFETIME_SECONDS}
        )

    def transport(self) -> httpx.AsyncBaseTransport:
        return httpx.MockTransport(self._handle)

    def enable_demo_buttons(self) -> None:
        """Turn on the one-tap demo buttons for this process only (nothing is written to .env)."""
        os.environ["DEMO_MODE"] = "true"
        for role, password in self.passwords.items():
            os.environ[f"DEMO_PASSWORD_{role.upper()}"] = password
