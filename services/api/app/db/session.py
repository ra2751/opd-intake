"""Runtime database engine for the API.

The target comes from DB_TARGET: the local Docker database by default, Supabase only when set
explicitly (CLAUDE.md §2, rule 10). The API connects as the owner role until the app_api login
role is set up in T8, so do not expose a running API against Supabase yet.
"""

import os

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.db.target import resolve_runtime_target
from app.db.url import read_database_url, to_async_url

LOCAL_HOSTS = {"localhost", "127.0.0.1"}


def runtime_database_url() -> str:
    target = resolve_runtime_target(os.environ.get("DB_TARGET"))
    raw = read_database_url(target.url_variable)
    if raw is None:
        raise RuntimeError(f"{target.url_variable} is not set")
    return raw


def make_engine(raw_url: str) -> AsyncEngine:
    url = to_async_url(raw_url)
    ssl = None if url.host in LOCAL_HOSTS else "require"
    return create_async_engine(url, connect_args={"ssl": ssl}, pool_pre_ping=True)
