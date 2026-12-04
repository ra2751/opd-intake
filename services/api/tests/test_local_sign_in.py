"""The devserver's local stand-in for Supabase Auth (app/auth/local_sign_in.py)."""

from __future__ import annotations

import os

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.local_sign_in import LocalSignIn
from app.main import create_app


@pytest.fixture
def local(monkeypatch: pytest.MonkeyPatch) -> LocalSignIn:
    monkeypatch.setenv("SUPABASE_URL", "http://supabase.invalid")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "publishable")
    stand_in = LocalSignIn()
    for name in ["DEMO_MODE", *(f"DEMO_PASSWORD_{r.upper()}" for r in stand_in.passwords)]:
        monkeypatch.delenv(name, raising=False)
    stand_in.enable_demo_buttons()
    return stand_in


def _client(local: LocalSignIn) -> TestClient:
    app = create_app(
        "postgresql://unused/db",
        verifier=local.verifier(),
        auth_transport=local.transport(),
    )
    return TestClient(app)


def test_demo_buttons_sign_in_with_the_right_role(local: LocalSignIn) -> None:
    assert os.environ["DEMO_MODE"] == "true"
    client = _client(local)
    assert client.get("/api/auth/config").json()["demo_roles"] == [
        "front_desk", "doctor", "manager", "admin",
    ]  # fmt: skip
    signed = client.post("/api/auth/demo-login", json={"role": "doctor"}).json()
    assert signed["user"]["role"] == "doctor"
    assert signed["user"]["email"] == "doctor@demo-hospital.test"
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {signed['access_token']}"})
    assert me.json()["role"] == "doctor"
    assert me.json()["clinic"] == "ORTHO"  # the demo doctor's own clinic queue


def test_a_wrong_password_or_unknown_email_is_refused(local: LocalSignIn) -> None:
    client = _client(local)
    wrong = {"email": "doctor@demo-hospital.test", "password": "guess"}
    assert client.post("/api/auth/login", json=wrong).status_code == 401
    stranger = {"email": "x@y.test", "password": local.passwords["doctor"]}
    assert client.post("/api/auth/login", json=stranger).status_code == 401


def test_each_run_has_its_own_key_and_passwords() -> None:
    a, b = LocalSignIn(), LocalSignIn()
    assert a.passwords != b.passwords
    request = httpx.Request("POST", "http://x/auth/v1/token", json={})
    assert a._handle(request).status_code == 400
