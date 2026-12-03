"""Runtime database engine for the API.

The API connects as the app_runtime login role (migration 0007), which inherits app_api: DML only,
no DDL, no DELETE. Locally its URL is RUNTIME_DATABASE_URL, written to .env by
`make runtime-role`. The runtime role is set up on the local database only for now; DB_TARGET=
supabase is refused until it exists there (CLAUDE.md §2, rule 10).
"""

from __future__ import annotations

import os

from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.db.target import SUPABASE, resolve_runtime_target
from app.db.url import read_database_url, to_async_url

LOCAL_HOSTS = {"localhost", "127.0.0.1"}
RUNTIME_URL_VARIABLE = "RUNTIME_DATABASE_URL"
RUNTIME_ROLE = "app_runtime"


def runtime_database_url() -> str:
    target = resolve_runtime_target(os.environ.get("DB_TARGET"))
    if target == SUPABASE:
        raise RuntimeError(
            "The app_runtime login role is set up on the local database only; "
            "running the API against Supabase is not enabled yet."
        )
    raw = read_database_url(RUNTIME_URL_VARIABLE)
    if raw is None:
        raise RuntimeError(f"{RUNTIME_URL_VARIABLE} is not set: run `make runtime-role`")
    return raw


def make_engine(raw_url: str) -> AsyncEngine:
    url = to_async_url(raw_url)
    ssl = None if url.host in LOCAL_HOSTS else "require"
    return create_async_engine(url, connect_args={"ssl": ssl}, pool_pre_ping=True)


def libpq_conninfo(raw_url: str) -> str:
    """The same database as a libpq URL, for psycopg (the LangGraph checkpointer)."""
    url: URL = to_async_url(raw_url).set(drivername="postgresql")
    rendered = url.render_as_string(hide_password=False)
    return rendered if url.host in LOCAL_HOSTS else f"{rendered}?sslmode=require"
