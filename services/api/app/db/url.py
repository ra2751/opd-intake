"""Resolve DATABASE_URL into a SQLAlchemy URL.

The Supabase password in .env may contain a literal '@'. Splitting on the last '@' keeps the host
correct either way, and percent-decoding means an encoded '%40' also works.
"""

import os
from pathlib import Path
from urllib.parse import unquote

from sqlalchemy.engine import URL

REPO_ROOT = Path(__file__).resolve().parents[4]
ENV_FILE = REPO_ROOT / ".env"
_ACCEPTED_SCHEMES = {"postgresql", "postgres"}


def read_database_url(name: str = "DATABASE_URL") -> str | None:
    """Return the named URL variable from the environment, else the repo .env file, else None."""
    value = os.environ.get(name)
    if value:
        return value
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip() or None
    return None


def to_async_url(raw: str) -> URL:
    """Convert a postgresql:// URL into an asyncpg SQLAlchemy URL."""
    scheme, sep, rest = raw.partition("://")
    if not sep or scheme not in _ACCEPTED_SCHEMES:
        raise ValueError("DATABASE_URL must start with postgresql://")
    userinfo, at, hostpart = rest.rpartition("@")
    if not at or ":" not in userinfo:
        raise ValueError("DATABASE_URL must include user:password@host")
    user, _, password = userinfo.partition(":")
    hostport, _, database = hostpart.partition("/")
    database = database.split("?", 1)[0]
    host, _, port = hostport.partition(":")
    if not host or not database:
        raise ValueError("DATABASE_URL must include host and database name")
    return URL.create(
        "postgresql+asyncpg",
        username=unquote(user),
        password=unquote(password),
        host=host,
        port=int(port) if port else 5432,
        database=database,
    )
