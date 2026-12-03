"""Langfuse v2 read-back: request shape and summary, with a mocked HTTP transport (no network)."""

import json
from datetime import UTC, datetime

import httpx

from app.config import LangfuseSettings
from app.llm.tracing import V2_OBSERVATIONS, fetch_generation, summarize_generation

SETTINGS = LangfuseSettings(public_key="pk", secret_key="sk", base_url="https://lf.example")
SINCE = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
UNTIL = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)

GENERATION: dict[str, object] = {
    "traceId": "abc",
    "type": "GENERATION",
    "name": "smoke.v1",
    "version": "smoke.v1",
    "sessionId": "s-1",
    "totalCost": 1.01e-05,
    "usageDetails": {"input": 81, "output": 4},
    "metadata": {"cost_inr": 0.000939, "attempts": 1, "redacted_entities": ["PERSON"]},
    "input": json.dumps(
        [{"role": "system", "content": "x"}, {"role": "user", "content": "I am [NAME]"}]
    ),
}


def _client(rows: list[dict[str, object]], seen: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": rows, "meta": {}})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_uses_v2_endpoint_with_trace_filter_and_window() -> None:
    seen: list[httpx.Request] = []
    span: dict[str, object] = {"traceId": "abc", "type": "SPAN"}
    row = fetch_generation(SETTINGS, "abc", SINCE, UNTIL, http=_client([span, GENERATION], seen))
    assert row is not None and row["type"] == "GENERATION"
    request = seen[0]
    assert str(request.url).startswith(f"https://lf.example{V2_OBSERVATIONS}?")
    params = request.url.params
    assert params["traceId"] == "abc"
    assert params["fromStartTime"] == "2026-12-03T09:00:00Z"
    assert params["toStartTime"] == "2026-12-03T10:00:00Z"
    assert "usage" in params["fields"] and "metadata" in params["fields"]


def test_fetch_returns_none_when_not_ingested() -> None:
    assert fetch_generation(SETTINGS, "abc", SINCE, UNTIL, http=_client([], [])) is None


def test_summary_shows_rupee_cost_and_redacted_user_message() -> None:
    summary = summarize_generation(GENERATION)
    assert summary["cost_inr"] == 0.000939 and summary["cost_usd"] == 1.01e-05
    assert summary["prompt_version"] == "smoke.v1"
    assert summary["stored_user_message"] == "I am [NAME]"
