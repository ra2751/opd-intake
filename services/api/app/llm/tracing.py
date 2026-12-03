"""Langfuse tracing for gateway calls (CLAUDE.md §3, observability).

The Langfuse host comes from LANGFUSE_BASE_URL and is passed explicitly to the client as
`base_url` (the SDK's `host` argument is deprecated). Only redacted messages are sent.
Langfuse stores cost in USD; the rupee cost is kept in the trace and observation metadata.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
from langfuse import Langfuse, propagate_attributes

from app.config import LangfuseSettings
from app.llm.gateway import TraceRecord

ClientFactory = Callable[..., Any]


def make_langfuse_client(settings: LangfuseSettings, factory: ClientFactory = Langfuse) -> Any:
    return factory(
        public_key=settings.public_key,
        secret_key=settings.secret_key,
        base_url=settings.base_url,
    )


class LangfuseTracer:
    def __init__(self, settings: LangfuseSettings, factory: ClientFactory = Langfuse) -> None:
        self._client = make_langfuse_client(settings, factory)

    def record(self, record: TraceRecord) -> str | None:
        trace_id: str = self._client.create_trace_id()
        metadata = {
            "prompt_version": record.prompt_id,
            "cost_inr": f"{record.cost_inr:.6f}",
            "cost_usd": f"{record.cost_usd:.8f}",
            "fallback_used": str(record.fallback_used).lower(),
            "attempts": ",".join(record.attempts),
            "redacted_entities": ",".join(record.redacted_entities) or "none",
        }
        with propagate_attributes(
            session_id=record.session_id,
            trace_name=record.prompt_id,
            version=record.prompt_id,
            metadata=metadata,
        ):
            generation = self._client.start_observation(
                trace_context={"trace_id": trace_id},
                name=record.prompt_id,
                as_type="generation",
                model=record.model,
                version=record.prompt_id,
                input=list(record.messages),
                output=record.output,
                usage_details={"input": record.tokens_in, "output": record.tokens_out},
                cost_details={"total": record.cost_usd},
                metadata={**metadata, "latency_ms": str(record.latency_ms)},
            )
            generation.end()
        return trace_id

    def trace_url(self, trace_id: str) -> str | None:
        url: str | None = self._client.get_trace_url(trace_id=trace_id)
        return url

    def flush(self) -> None:
        self._client.flush()


# ---- Reading traces back ---------------------------------------------------------------------
# Langfuse Cloud removed the v1 trace API (GET /api/public/traces/{id}) on 2026-11-16. Trace data
# is read from GET /api/public/v2/observations, filtered by traceId and a start-time window.

V2_OBSERVATIONS = "/api/public/v2/observations"
_FIELDS = "core,basic,usage,io,metadata"


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def fetch_generation(
    settings: LangfuseSettings,
    trace_id: str,
    since: datetime,
    until: datetime,
    http: httpx.Client | None = None,
) -> dict[str, Any] | None:
    """Return the generation observation of a trace, or None if it is not ingested yet."""
    client = http or httpx.Client(auth=(settings.public_key, settings.secret_key), timeout=30)
    try:
        response = client.get(
            f"{settings.base_url}{V2_OBSERVATIONS}",
            params={
                "traceId": trace_id,
                "fromStartTime": _iso(since),
                "toStartTime": _iso(until),
                "fields": _FIELDS,
                "limit": 50,
            },
        )
        response.raise_for_status()
        rows: list[dict[str, Any]] = response.json().get("data", [])
    finally:
        if http is None:
            client.close()
    return next((r for r in rows if r.get("type") == "GENERATION"), None)


def summarize_generation(row: dict[str, Any]) -> dict[str, Any]:
    """The fields worth showing: names, versions, usage, cost in USD and rupees, redacted input."""
    raw_input = row.get("input")
    messages = json.loads(raw_input) if isinstance(raw_input, str) else (raw_input or [])
    user = next((m.get("content") for m in messages if m.get("role") == "user"), None)
    metadata = row.get("metadata") or {}
    return {
        "trace_id": row.get("traceId"),
        "name": row.get("name"),
        "prompt_version": row.get("version"),
        "session_id": row.get("sessionId"),
        "attempts": metadata.get("attempts"),
        "fallback_used": metadata.get("fallback_used"),
        "usage": row.get("usageDetails"),
        "cost_usd": row.get("totalCost"),
        "cost_inr": metadata.get("cost_inr"),
        "redacted_entities": metadata.get("redacted_entities"),
        "stored_user_message": user,
    }
