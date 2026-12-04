"""Staff sign-in (T12): Supabase access tokens, role guards, login and demo login.

Tokens are signed here with a throwaway ES256 key, the same kind Supabase uses, and Supabase
itself is replaced by httpx's mock transport: no network, no real accounts.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app.auth.tokens import TokenError, TokenVerifier
from app.main import create_app

URL = "https://project.supabase.test"
ISSUER = f"{URL}/auth/v1"
KEY = ec.generate_private_key(ec.SECP256R1())
OTHER_KEY = ec.generate_private_key(ec.SECP256R1())


def _jwk(key: ec.EllipticCurvePrivateKey, kid: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
    return data | {"kid": kid, "alg": "ES256", "use": "sig"}


JWKS = {"keys": [_jwk(KEY, "k1")]}


def token(
    role: str | None = "doctor",
    *,
    key: ec.EllipticCurvePrivateKey = KEY,
    kid: str = "k1",
    exp: float | None = None,
    iss: str = ISSUER,
    aud: str = "authenticated",
    email: str = "doctor@demo-hospital.test",
    clinic: str | None = None,
) -> str:
    claims: dict[str, Any] = {
        "sub": f"user-{role}",
        "email": email,
        "role": "authenticated",  # Supabase's own claim: never used as the staff role
        "aud": aud,
        "iss": iss,
        "exp": int(exp if exp is not None else time.time() + 3600),
        "app_metadata": ({"role": role} if role else {}) | ({"clinic": clinic} if clinic else {}),
    }
    return jwt.encode(claims, key, algorithm="ES256", headers={"kid": kid})


@pytest.fixture(autouse=True)
def _no_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """Only what each test sets counts: the developer's .env (demo passwords, DEMO_MODE) is not
    read here."""
    monkeypatch.setattr("app.config.ENV_FILE", tmp_path / "no.env")
    for name in ("DEMO_MODE", "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "AUTH_DEV_HEADERS"):
        monkeypatch.delenv(name, raising=False)
    for role in ("FRONT_DESK", "DOCTOR", "MANAGER", "ADMIN"):
        monkeypatch.delenv(f"DEMO_PASSWORD_{role}", raising=False)


def verifier() -> TokenVerifier:
    return TokenVerifier(issuer=ISSUER, jwks=JWKS)


def verify(raw: str) -> Any:
    return asyncio.run(verifier().verify(raw))


# ---- tokens ----


def test_a_valid_token_gives_the_role_from_app_metadata() -> None:
    actor = verify(token("front_desk", email="frontdesk@demo-hospital.test"))
    assert (actor.id, actor.role, actor.email) == (
        "user-front_desk",
        "front_desk",
        "frontdesk@demo-hospital.test",
    )


def test_a_doctor_token_carries_the_clinic_from_app_metadata() -> None:
    assert verify(token("doctor", clinic="ORTHO")).clinic == "ORTHO"
    assert verify(token("doctor")).clinic is None  # no clinic set: the doctor page refuses


@pytest.mark.parametrize(
    "bad",
    [
        token(exp=time.time() - 120),  # expired (past the 30 s leeway)
        token(iss="https://someone-else.supabase.test/auth/v1"),
        token(aud="anon"),
        token(key=OTHER_KEY),  # forged: signed with a different key
        token(kid="unknown"),
        token(None),  # signed in, but no staff role
        token("superuser"),  # not one of our roles
        "not-a-token",
    ],
    ids=["expired", "issuer", "audience", "forged", "unknown-key", "no-role", "bad-role", "junk"],
)
def test_bad_tokens_are_refused(bad: str) -> None:
    with pytest.raises(TokenError):
        verify(bad)


def test_keys_are_fetched_from_supabase_and_refetched_when_they_rotate() -> None:
    served = [{"keys": [_jwk(OTHER_KEY, "old")]}, JWKS]
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json=served[min(len(calls), 2) - 1])

    v = TokenVerifier.for_supabase(URL)
    v.transport = httpx.MockTransport(handler)
    actor = asyncio.run(v.verify(token("manager")))
    assert actor.role == "manager"
    assert calls == [f"{ISSUER}/.well-known/jwks.json"] * 2  # unknown kid: fetched once more


# ---- role guards over HTTP (refused before any database work) ----


def _client(**kwargs: Any) -> TestClient:
    return TestClient(create_app("postgresql://unused/db", verifier=verifier(), **kwargs))


@pytest.mark.parametrize(
    ("role", "method", "path"),
    [
        ("doctor", "GET", "/api/manager/noshow/high-risk"),
        ("doctor", "GET", "/api/manager/learning"),
        ("doctor", "GET", "/api/staff/queue"),
        ("doctor", "POST", "/api/staff/sessions/00000000-0000-0000-0000-000000000000/decision"),
        ("front_desk", "GET", "/api/doctor/next"),
        ("front_desk", "GET", "/api/manager/learning"),
        ("front_desk", "GET", "/api/learning/queue"),
        ("manager", "GET", "/api/doctor/next"),
        ("admin", "GET", "/api/doctor/next"),
    ],
)
def test_each_role_is_refused_outside_its_own_screens(role: str, method: str, path: str) -> None:
    body = {"action": "accept"} if method == "POST" else None
    response = _client().request(
        method, path, json=body, headers={"Authorization": f"Bearer {token(role)}"}
    )
    assert response.status_code == 403


def test_no_token_or_a_bad_token_is_401() -> None:
    client = _client()
    assert client.get("/api/staff/queue").status_code == 401
    bad = {"Authorization": f"Bearer {token(key=OTHER_KEY)}"}
    assert client.get("/api/staff/queue", headers=bad).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_dev_headers_are_ignored_unless_switched_on() -> None:
    headers = {"X-Actor-Id": "x", "X-Actor-Role": "manager"}
    assert _client().get("/api/manager/learning", headers=headers).status_code == 401


def test_me_reports_the_signed_in_role() -> None:
    raw = token("doctor")
    me = _client().get("/api/auth/me", headers={"Authorization": f"Bearer {raw}"})
    assert me.status_code == 200 and me.json()["role"] == "doctor"


# ---- login and demo login (Supabase replaced by a mock) ----


class FakeSupabase:
    def __init__(self, role: str | None = "front_desk") -> None:
        self.role = role
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body | {"apikey": request.headers.get("apikey")})
        if body["password"] != "right-password":
            return httpx.Response(400, json={"error": "invalid_grant"})
        raw = token(self.role, email=body["email"])
        return httpx.Response(200, json={"access_token": raw, "expires_in": 3600})


@pytest.fixture
def supabase_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPABASE_URL", URL)
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test")


def test_login_returns_a_token_and_the_role(supabase_env: None) -> None:
    fake = FakeSupabase("front_desk")
    client = _client(auth_transport=httpx.MockTransport(fake))
    ok = client.post("/api/auth/login", json={"email": "Desk@X.test", "password": "right-password"})
    assert ok.status_code == 200
    assert ok.json()["user"]["role"] == "front_desk" and ok.json()["access_token"]
    assert fake.requests[0]["email"] == "desk@x.test"
    assert fake.requests[0]["apikey"] == "sb_publishable_test"
    wrong = client.post("/api/auth/login", json={"email": "desk@x.test", "password": "nope"})
    assert wrong.status_code == 401


def test_an_account_without_a_staff_role_cannot_sign_in(supabase_env: None) -> None:
    client = _client(auth_transport=httpx.MockTransport(FakeSupabase(role=None)))
    r = client.post("/api/auth/login", json={"email": "p@x.test", "password": "right-password"})
    assert r.status_code == 403


def test_demo_login_is_off_unless_demo_mode(
    supabase_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("DEMO_PASSWORD_DOCTOR", "right-password")
    client = _client(auth_transport=httpx.MockTransport(FakeSupabase("doctor")))
    assert client.get("/api/auth/config").json() == {"demo_mode": False, "demo_roles": []}
    assert client.post("/api/auth/demo-login", json={"role": "doctor"}).status_code == 404


def test_demo_login_signs_in_with_the_password_from_the_environment(
    supabase_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("DEMO_PASSWORD_DOCTOR", "right-password")
    fake = FakeSupabase("doctor")
    client = _client(auth_transport=httpx.MockTransport(fake))
    assert client.get("/api/auth/config").json() == {"demo_mode": True, "demo_roles": ["doctor"]}
    r = client.post("/api/auth/demo-login", json={"role": "doctor"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "doctor"
    assert fake.requests[0]["email"] == "doctor@demo-hospital.test"
    assert "right-password" not in r.text  # the password never goes back to the browser
    assert client.post("/api/auth/demo-login", json={"role": "manager"}).status_code == 503
