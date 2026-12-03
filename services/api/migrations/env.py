"""Alembic environment. Runs migrations asynchronously against Supabase Postgres (asyncpg)."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db.url import read_database_url, to_async_url

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = None  # migrations are hand-written SQL; no autogenerate


def _database_url() -> str:
    raw = read_database_url()
    if raw is None:
        raise RuntimeError("DATABASE_URL is not set in the environment or in .env")
    return to_async_url(raw).render_as_string(hide_password=False)


def run_migrations_offline() -> None:
    context.configure(url=_database_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def _do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


_LOCAL_HOSTS = {"localhost", "127.0.0.1"}


async def _run_async_migrations() -> None:
    url = _database_url()
    host = make_url(url).host
    # TLS for every remote database (Supabase); plain TCP only for the local Docker test database.
    ssl = None if host in _LOCAL_HOSTS else "require"
    engine = create_async_engine(url, poolclass=NullPool, connect_args={"ssl": ssl})
    async with engine.connect() as connection:
        await connection.run_sync(_do_run_migrations)
    await engine.dispose()


def run_migrations_online() -> None:
    asyncio.run(_run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
