"""Alembic environment. Runs migrations asynchronously against Postgres (asyncpg).

Target selection (CLAUDE.md §2, rule 10): local Docker test database by default; Supabase only
with MIGRATE_TARGET=supabase in the process environment; no downgrades against Supabase.
"""

import asyncio
import logging
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db.target import MigrationTarget, resolve_migration_target
from app.db.url import read_database_url, to_async_url

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

log = logging.getLogger("alembic.env")
target_metadata = None  # migrations are hand-written SQL; no autogenerate
_LOCAL_HOSTS = {"localhost", "127.0.0.1"}


def _command_name() -> str | None:
    """Name of the CLI command (upgrade, downgrade, ...). None when called through the API."""
    opts = config.cmd_opts
    if opts is None or not hasattr(opts, "cmd"):
        return None
    return str(getattr(opts.cmd[0], "__name__", "")) or None


def _target_url() -> tuple[MigrationTarget, str]:
    target = resolve_migration_target(os.environ.get("MIGRATE_TARGET"), _command_name())
    raw = read_database_url(target.url_variable)
    if raw is None:
        raise RuntimeError(f"{target.url_variable} is not set")
    url = to_async_url(raw)
    log.info("Migration target: %s (%s:%s/%s)", target.name, url.host, url.port, url.database)
    return target, url.render_as_string(hide_password=False)


def run_migrations_offline() -> None:
    _, url = _target_url()
    context.configure(url=url, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def _do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async_migrations() -> None:
    _, url = _target_url()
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
