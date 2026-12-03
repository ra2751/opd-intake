"""Writes app.ai_session_metrics: one row per intake session, accumulated across calls."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.llm.gateway import MetricsUpdate

UPSERT = text(
    """
    INSERT INTO app.ai_session_metrics AS m (
        session_id, model, llm_calls, tokens_in, tokens_out, cost_inr, latency_ms_max,
        fallback_used, cap_hit, prompt_version, rules_version
    ) VALUES (
        :session_id, :model, :llm_calls, :tokens_in, :tokens_out, :cost_inr, :latency_ms,
        :fallback_used, :cap_hit, :prompt_version, :rules_version
    )
    ON CONFLICT (session_id) DO UPDATE SET
        model = COALESCE(EXCLUDED.model, m.model),
        llm_calls = m.llm_calls + EXCLUDED.llm_calls,
        tokens_in = m.tokens_in + EXCLUDED.tokens_in,
        tokens_out = m.tokens_out + EXCLUDED.tokens_out,
        cost_inr = m.cost_inr + EXCLUDED.cost_inr,
        latency_ms_max = GREATEST(m.latency_ms_max, EXCLUDED.latency_ms_max),
        fallback_used = m.fallback_used OR EXCLUDED.fallback_used,
        cap_hit = m.cap_hit OR EXCLUDED.cap_hit,
        prompt_version = EXCLUDED.prompt_version,
        rules_version = EXCLUDED.rules_version
    """
)


class DbMetricsSink:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def record(self, update: MetricsUpdate) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                UPSERT,
                {
                    "session_id": update.session_id,
                    "model": update.model,
                    "llm_calls": update.llm_calls,
                    "tokens_in": update.tokens_in,
                    "tokens_out": update.tokens_out,
                    "cost_inr": update.cost_inr,
                    "latency_ms": update.latency_ms,
                    "fallback_used": update.fallback_used,
                    "cap_hit": update.cap_hit,
                    "prompt_version": update.prompt_version,
                    "rules_version": update.rules_version,
                },
            )
