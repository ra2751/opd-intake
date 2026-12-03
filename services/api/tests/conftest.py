"""Shared fixtures.

Integration tests use TEST_DATABASE_URL (the local Docker database) and never the Supabase
DATABASE_URL. The session fixture applies `alembic upgrade head` to the test database first.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.db.url import read_database_url, to_async_url

API_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def test_database_url() -> str:
    raw = read_database_url("TEST_DATABASE_URL")
    if raw is None:
        pytest.fail(
            "TEST_DATABASE_URL is not set. Run `docker compose up -d`, "
            "then set TEST_DATABASE_URL in .env."
        )
    host = to_async_url(raw).host or ""
    if "supabase" in host:
        pytest.fail("TEST_DATABASE_URL points at Supabase. Tests must use the local test database.")
    return raw


@pytest.fixture(scope="session")
def migrated_test_db(test_database_url: str) -> Iterator[str]:
    """Run `alembic upgrade head` against the test database, then yield its URL."""
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = test_database_url
    try:
        cfg = Config(str(API_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(API_ROOT / "migrations"))
        cfg.set_main_option("version_path_separator", "os")
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
    yield test_database_url
