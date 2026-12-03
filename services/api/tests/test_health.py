"""GET /health contract test, driven through the raw ASGI interface (no extra test deps)."""

import asyncio
import json
from collections.abc import MutableMapping
from typing import Any

from app import __version__
from app.main import app


async def _get(path: str) -> tuple[int, dict[str, Any]]:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
    }
    status = 0
    body = b""
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: MutableMapping[str, Any]) -> None:
        nonlocal status, body
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            body += message.get("body", b"")

    await app(scope, receive, send)
    return status, json.loads(body)


def test_health_returns_ok() -> None:
    status, payload = asyncio.run(_get("/health"))
    assert status == 200
    assert payload == {"status": "ok", "version": __version__}
