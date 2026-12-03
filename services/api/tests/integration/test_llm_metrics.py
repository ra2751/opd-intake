"""ai_session_metrics upsert: one row per session, accumulated across gateway calls.

Runs against TEST_DATABASE_URL only. The test session and its metrics row are removed afterwards.
"""

import asyncio
from uuid import UUID

import pytest
from sqlalchemy import text

from app.db.session import make_engine
from app.llm.gateway import MetricsUpdate
from app.llm.metrics import DbMetricsSink

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("migrated_test_db")]


def _update(session_id: UUID, **overrides: object) -> MetricsUpdate:
    values: dict[str, object] = {
        "session_id": session_id,
        "model": "gemini/gemini-3.8-flash",
        "llm_calls": 1,
        "tokens_in": 100,
        "tokens_out": 20,
        "cost_inr": 0.012345,
        "latency_ms": 900,
        "fallback_used": False,
        "cap_hit": False,
        "prompt_version": "smoke.v1",
        "rules_version": "3",
    }
    values.update(overrides)
    return MetricsUpdate(**values)  # type: ignore[arg-type]


def test_metrics_accumulate_per_session(test_database_url: str) -> None:
    async def body() -> None:
        engine = make_engine(test_database_url)
        try:
            async with engine.begin() as conn:
                session_id = (
                    await conn.execute(
                        text("INSERT INTO app.intake_sessions DEFAULT VALUES RETURNING id")
                    )
                ).scalar_one()
            try:
                sink = DbMetricsSink(engine)
                await sink.record(_update(session_id))
                await sink.record(
                    _update(
                        session_id,
                        model="anthropic/claude-haiku-5-5",
                        llm_calls=3,
                        tokens_in=50,
                        tokens_out=10,
                        cost_inr=0.000939,
                        latency_ms=1500,
                        fallback_used=True,
                    )
                )
                await sink.record(
                    _update(
                        session_id,
                        model=None,
                        llm_calls=0,
                        tokens_in=0,
                        tokens_out=0,
                        cost_inr=0.0,
                        latency_ms=None,
                        cap_hit=True,
                    )
                )
                async with engine.connect() as conn:
                    row = (
                        await conn.execute(
                            text(
                                "SELECT model, llm_calls, tokens_in, tokens_out, cost_inr, "
                                "latency_ms_max, fallback_used, cap_hit, prompt_version, "
                                "rules_version FROM app.ai_session_metrics WHERE session_id = :s"
                            ),
                            {"s": session_id},
                        )
                    ).one()
                assert row.model == "anthropic/claude-haiku-5-5"  # a NULL model keeps the last
                assert (row.llm_calls, row.tokens_in, row.tokens_out) == (4, 150, 30)
                # 6 decimal places are kept (migration 0006): 0.012345 + 0.000939
                assert str(row.cost_inr) == "0.013284"
                assert row.latency_ms_max == 1500
                assert row.fallback_used is True and row.cap_hit is True
                assert (row.prompt_version, row.rules_version) == ("smoke.v1", "3")
            finally:
                async with engine.begin() as conn:
                    await conn.execute(
                        text("DELETE FROM app.ai_session_metrics WHERE session_id = :s"),
                        {"s": session_id},
                    )
                    await conn.execute(
                        text("DELETE FROM app.intake_sessions WHERE id = :s"), {"s": session_id}
                    )
        finally:
            await engine.dispose()

    asyncio.run(body())
