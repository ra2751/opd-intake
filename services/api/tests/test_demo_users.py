"""The demo staff accounts script (T12), against a fake Supabase admin API."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from app.auth.demo_users import ensure_demo_users


def test_creates_missing_users_updates_existing_ones_and_sets_the_role() -> None:
    seen: list[tuple[str, str, dict[str, Any] | None]] = []
    existing = [{"id": "u-doc", "email": "doctor@demo-hospital.test"}]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        seen.append((request.method, request.url.path, body))
        assert request.headers["apikey"] == "sb_secret_test"
        assert "authorization" not in request.headers  # new secret keys go in apikey only
        if request.method == "GET":
            return httpx.Response(200, json={"users": existing})
        return httpx.Response(200, json={"id": "new"})

    done = asyncio.run(
        ensure_demo_users(
            "https://project.supabase.test",
            "sb_secret_test",
            {"doctor": "pw-doc", "front_desk": "pw-desk"},
            httpx.MockTransport(handler),
        )
    )
    assert done == [
        "doctor@demo-hospital.test (doctor) updated",
        "frontdesk@demo-hospital.test (front_desk) created",
    ]
    writes = [(m, p, b) for m, p, b in seen if m != "GET"]
    assert writes[0][0] == "PUT" and writes[0][1] == "/auth/v1/admin/users/u-doc"
    assert writes[0][2] == {"password": "pw-doc",
                            "app_metadata": {"role": "doctor", "clinic": "ORTHO"},
                            "email_confirm": True}  # fmt: skip
    assert writes[1][0] == "POST" and writes[1][2] is not None
    assert writes[1][2]["email"] == "frontdesk@demo-hospital.test"
    assert writes[1][2]["app_metadata"] == {"role": "front_desk"}
    assert all("pw-" not in line for line in done)  # passwords are never printed
