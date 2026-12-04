"""FastAPI application. Mounts /api (kiosk intake, staff sign-in, front desk, doctor, manager,
learning loop) and /his (simulated HIS)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import cast

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine

from app import __version__
from app.agent.runtime import GatewayFactory, default_gateway, intake_runtime
from app.agent.service import KioskError
from app.auth.tokens import TokenVerifier, verifier_from_env
from app.config import read_env
from app.db.session import make_engine, runtime_database_url
from app.his_sim import router as his_router
from app.his_sim.routes import HisError, operation_outcome
from app.routers.admin import router as admin_router
from app.routers.auth import router as auth_router
from app.routers.doctor import router as doctor_router
from app.routers.governance import router as governance_router
from app.routers.intake import router as intake_router
from app.routers.learning import router as learning_router
from app.routers.manager import router as manager_router
from app.routers.staff import router as staff_router


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    raw = cast(str | None, app.state.database_url) or runtime_database_url()
    engine = make_engine(raw)
    app.state.engine = engine
    async with AsyncExitStack() as stack:
        # The agent reaches the HIS only over HTTP (CLAUDE.md §4), even though it runs here.
        his_base_url = cast(str | None, app.state.his_base_url) or read_env("HIS_BASE_URL")
        if his_base_url:
            app.state.intake = await stack.enter_async_context(
                intake_runtime(
                    engine, raw, his_base_url, app.state.gateway_factory, app.state.test_traffic
                )
            )
        yield
    await engine.dispose()


def create_app(
    database_url: str | None = None,
    *,
    his_base_url: str | None = None,
    gateway_factory: GatewayFactory = default_gateway,
    dev_auth: bool = False,
    test_traffic: bool = False,
    verifier: TokenVerifier | None = None,
    auth_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Build the app. The database is resolved at startup, not at import. `dev_auth` turns on
    the development staff headers (app/auth/roles.py); tests only. `test_traffic` marks every
    session this app creates as a test session (eval suite, demo script, tests). `verifier`
    checks staff sign-in tokens (default: Supabase's public keys from SUPABASE_URL);
    `auth_transport` replaces the network for Supabase sign-in calls (tests)."""
    app = FastAPI(title="OPD Intake API", version=__version__, lifespan=_lifespan)
    app.state.database_url = database_url
    app.state.his_base_url = his_base_url
    app.state.gateway_factory = gateway_factory
    app.state.engine = cast(AsyncEngine | None, None)
    app.state.intake = None
    app.state.dev_auth = dev_auth
    app.state.test_traffic = test_traffic
    app.state.verifier = verifier or verifier_from_env()
    app.state.auth_transport = auth_transport

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    app.include_router(his_router, prefix="/his")
    app.include_router(intake_router)
    app.include_router(auth_router)
    app.include_router(staff_router)
    app.include_router(doctor_router)
    app.include_router(manager_router)
    app.include_router(learning_router)
    app.include_router(governance_router)
    app.include_router(admin_router)

    @app.exception_handler(HisError)
    async def _his_error(_request: Request, exc: HisError) -> JSONResponse:
        return operation_outcome(exc)

    @app.exception_handler(KioskError)
    async def _kiosk_error(_request: Request, exc: KioskError) -> JSONResponse:
        return JSONResponse({"detail": exc.message}, status_code=exc.status)

    return app


app = create_app()
