"""FastAPI application. Mounts /api (later tasks) and /his (simulated HIS)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import cast

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine

from app import __version__
from app.db.session import make_engine, runtime_database_url
from app.his_sim import router as his_router
from app.his_sim.routes import HisError, operation_outcome


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    raw = cast(str | None, app.state.database_url) or runtime_database_url()
    engine = make_engine(raw)
    app.state.engine = engine
    yield
    await engine.dispose()


def create_app(database_url: str | None = None) -> FastAPI:
    """Build the app. The database is resolved at startup, not at import."""
    app = FastAPI(title="OPD Intake API", version=__version__, lifespan=_lifespan)
    app.state.database_url = database_url
    app.state.engine = cast(AsyncEngine | None, None)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    app.include_router(his_router, prefix="/his")

    @app.exception_handler(HisError)
    async def _his_error(_request: Request, exc: HisError) -> JSONResponse:
        return operation_outcome(exc)

    return app


app = create_app()
