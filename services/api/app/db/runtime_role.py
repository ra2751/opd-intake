"""Give the app_runtime login role a password on the LOCAL database and save its URL to .env.

    cd services/api && uv run python -m app.db.runtime_role     (or: make runtime-role)

Local only (CLAUDE.md §2, rule 10): it reads TEST_DATABASE_URL and refuses any non-local host.
A new random password is set each run; RUNTIME_DATABASE_URL in .env is replaced. The password is
never printed. The local database lives in tmpfs, so rerun this after the container restarts.
"""

from __future__ import annotations

import asyncio
import secrets
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import URL

from app.config import ENV_FILE
from app.db.session import LOCAL_HOSTS, RUNTIME_ROLE, RUNTIME_URL_VARIABLE, make_engine
from app.db.url import read_database_url, to_async_url


def runtime_url(owner_raw_url: str, password: str) -> str:
    """The owner's database URL with the runtime role's user and password."""
    owner: URL = to_async_url(owner_raw_url)
    return f"postgresql://{RUNTIME_ROLE}:{password}@{owner.host}:{owner.port}/{owner.database}"


async def set_password(owner_raw_url: str, password: str) -> None:
    if not password.replace("-", "").replace("_", "").isalnum():
        raise ValueError("password must be URL-safe")  # it is inlined into DDL below
    engine = make_engine(owner_raw_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"ALTER ROLE {RUNTIME_ROLE} WITH LOGIN PASSWORD '{password}'"))
    finally:
        await engine.dispose()


def write_env_line(env_file: Path, name: str, value: str) -> None:
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    kept = [line for line in lines if not line.startswith(f"{name}=")]
    kept.append(f"{name}={value}")
    env_file.write_text("\n".join(kept) + "\n", encoding="utf-8")


def main() -> int:
    owner = read_database_url("TEST_DATABASE_URL")
    if owner is None:
        print("TEST_DATABASE_URL is not set")
        return 2
    if to_async_url(owner).host not in LOCAL_HOSTS:
        print("refusing: TEST_DATABASE_URL is not a local database")
        return 2
    password = secrets.token_urlsafe(24)
    asyncio.run(set_password(owner, password))
    write_env_line(ENV_FILE, RUNTIME_URL_VARIABLE, runtime_url(owner, password))
    print(
        f"{RUNTIME_ROLE} password set on the local database; {RUNTIME_URL_VARIABLE} written to .env"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
