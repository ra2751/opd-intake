"""Build the intake service for the running API: checkpointer, gateway, HIS client, graph."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any, Final

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.graph import AgentDeps, build_graph
from app.agent.service import IntakeService
from app.agent.store import IntakeStore
from app.config import ConfigError, LangfuseSettings, LLMSettings
from app.db.session import libpq_conninfo
from app.his_adapter.client import HisClient
from app.llm.gateway import Gateway, Tracer
from app.llm.metrics import DbMetricsSink
from app.llm.prompts import load_prompt
from app.llm.tracing import LangfuseTracer
from app.questions.bank import load_bank
from app.safety.rules import load_rules

log = logging.getLogger(__name__)

GatewayFactory = Callable[[AsyncEngine], Gateway | None]
# The live next_step prompt (name, version); the governance tab shows it.
NEXT_STEP_PROMPT: Final[tuple[str, int]] = ("next_step", 6)


def default_gateway(engine: AsyncEngine) -> Gateway | None:
    """The real gateway when LLM keys are set; None (fixed questionnaire only) otherwise."""
    try:
        settings = LLMSettings.from_env()
    except ConfigError as exc:
        log.warning("LLM not configured, the kiosk uses the fixed questionnaire: %s", exc)
        return None
    tracer: Tracer | None = None
    try:
        tracer = LangfuseTracer(LangfuseSettings.from_env())
    except ConfigError:
        log.warning("Langfuse not configured: LLM calls are not traced")
    return Gateway(settings, tracer=tracer, metrics=DbMetricsSink(engine))


@asynccontextmanager
async def intake_runtime(
    engine: AsyncEngine,
    raw_url: str,
    his_base_url: str,
    gateway_factory: GatewayFactory = default_gateway,
    test_traffic: bool = False,
) -> AsyncIterator[IntakeService]:
    pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]] = AsyncConnectionPool(
        libpq_conninfo(raw_url),
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": "-c search_path=agent",
        },
        min_size=1,
        max_size=5,
        open=False,
    )
    await pool.open()
    try:
        deps = AgentDeps(
            store=IntakeStore(engine, test_traffic),
            bank=load_bank(),
            rules=load_rules(),
            gateway=gateway_factory(engine),
            his=lambda: HisClient(his_base_url),
            next_step_prompt=load_prompt(*NEXT_STEP_PROMPT),
        )
        yield IntakeService(deps, build_graph(deps, AsyncPostgresSaver(pool)))
    finally:
        await pool.close()
