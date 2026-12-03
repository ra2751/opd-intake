"""Manual smoke test: exactly ONE real call per provider. Never run in CI.

    cd services/api && uv run python -m app.llm.smoke --confirm-real-calls

Sends the smoke.v1 prompt once to the primary model and once to the fallback model (each model
tried once, no retry, no fallback), traces both to Langfuse, writes app.ai_session_metrics in the
local database (DB_TARGET, default local), then reads each trace back from the Langfuse API.
The text contains a made-up name and phone number to show they are redacted in the real trace.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text

from app.config import LangfuseSettings, LLMSettings
from app.db.session import make_engine, runtime_database_url
from app.llm.gateway import Gateway, LLMResult, SessionBudget
from app.llm.metrics import DbMetricsSink
from app.llm.prompts import load_prompt
from app.llm.redaction import KnownPII
from app.llm.tracing import LangfuseTracer, fetch_generation, summarize_generation

FAKE_PII = KnownPII(name="Testa Patientkumar", phone="+91 90000 12345", locality="Demopura")
SMOKE_TEXT = (
    "My name is Testa Patientkumar from Demopura, phone 90000 12345. "
    "Age 45, female. This is a connectivity check."
)
TRACE_WAIT_S = 90


def _fetch_trace(
    settings: LangfuseSettings, trace_id: str, since: datetime
) -> dict[str, Any] | None:
    """Poll the Langfuse v2 observations API until the trace's generation is ingested."""
    deadline = time.monotonic() + TRACE_WAIT_S
    while time.monotonic() < deadline:
        row = fetch_generation(settings, trace_id, since, datetime.now(UTC) + timedelta(minutes=1))
        if row is not None:
            return row
        time.sleep(3)
    return None


def _print_result(label: str, result: LLMResult, url: str | None) -> None:
    print(f"\n[{label}] model={result.model}")
    print(f"  reply: {result.text.strip()!r}")
    print(
        f"  tokens: in={result.tokens_in} out={result.tokens_out}  latency={result.latency_ms} ms"
    )
    print(f"  cost: ${result.cost_usd:.8f} = Rs {result.cost_inr:.6f} (known={result.cost_known})")
    print(f"  prompt: {result.prompt_id}  trace_id: {result.trace_id}")
    print(f"  trace url: {url}")


def _print_trace(row: dict[str, Any]) -> None:
    for key, value in summarize_generation(row).items():
        print(f"  langfuse {key}: {json.dumps(value, ensure_ascii=False)}")


async def run(only: str | None = None) -> int:
    llm = LLMSettings.from_env()
    langfuse = LangfuseSettings.from_env()
    tracer = LangfuseTracer(langfuse)
    engine = make_engine(runtime_database_url())
    prompt = load_prompt("smoke", 1)
    started = datetime.now(UTC) - timedelta(minutes=1)
    try:
        async with engine.begin() as conn:
            session_id = (
                await conn.execute(
                    text("INSERT INTO app.intake_sessions DEFAULT VALUES RETURNING id")
                )
            ).scalar_one()
        gateway = Gateway(llm, tracer=tracer, metrics=DbMetricsSink(engine))
        results: list[tuple[str, LLMResult]] = []
        targets = (("primary", llm.primary_model), ("fallback", llm.fallback_model))
        for label, model in (t for t in targets if only in (None, t[0])):
            result = await gateway.complete(
                SessionBudget(session_id),
                prompt,
                SMOKE_TEXT,
                pii=FAKE_PII,
                max_tokens=200,
                models=[model],
            )
            results.append((label, result))
        tracer.flush()
        for label, result in results:
            url = tracer.trace_url(result.trace_id) if result.trace_id else None
            _print_result(label, result, url)

        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT model, llm_calls, tokens_in, tokens_out, cost_inr, "
                        "fallback_used, prompt_version, rules_version "
                        "FROM app.ai_session_metrics WHERE session_id = :s"
                    ),
                    {"s": session_id},
                )
            ).one()
        print(f"\n[ai_session_metrics] session={session_id} {dict(row._mapping)}")

        print("\n[langfuse] reading traces back from the public API ...")
        for label, result in results:
            body = _fetch_trace(langfuse, result.trace_id, started) if result.trace_id else None
            print(f"[{label}]")
            if body is None:
                print("  trace not available yet")
            else:
                _print_trace(body)
        return 0
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirm-real-calls",
        action="store_true",
        help="required: makes one paid call to each provider",
    )
    parser.add_argument(
        "--only",
        choices=("primary", "fallback"),
        help="call just one provider (one paid call)",
    )
    args = parser.parse_args()
    if os.environ.get("CI"):
        print("refusing to run in CI: the smoke test makes real, paid calls")
        return 2
    if not args.confirm_real_calls:
        print("refusing: pass --confirm-real-calls (one real, paid call per provider)")
        return 2
    return asyncio.run(run(args.only))


if __name__ == "__main__":
    sys.exit(main())
