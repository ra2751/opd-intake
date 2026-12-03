"""DATABASE_URL parsing: an unencoded '@' in the password must not break the host."""

import pytest

from app.db.url import to_async_url


def test_literal_at_in_password_keeps_host() -> None:
    url = to_async_url("postgresql://user.ref:pa@ss@db.example.com:5432/postgres")
    assert url.drivername == "postgresql+asyncpg"
    assert url.username == "user.ref"
    assert url.password == "pa@ss"
    assert url.host == "db.example.com"
    assert url.port == 5432
    assert url.database == "postgres"


def test_percent_encoded_at_in_password_is_decoded() -> None:
    url = to_async_url("postgresql://user.ref:pa%40ss@db.example.com:5432/postgres")
    assert url.password == "pa@ss"
    assert url.host == "db.example.com"


def test_default_port_and_query_string_are_handled() -> None:
    url = to_async_url("postgres://u:p@host.example/app?sslmode=require")
    assert url.port == 5432
    assert url.database == "app"


@pytest.mark.parametrize(
    "raw",
    [
        "mysql://u:p@host/db",
        "postgresql://host/db",
        "postgresql://u:p@host",
    ],
)
def test_rejects_malformed_urls(raw: str) -> None:
    with pytest.raises(ValueError):
        to_async_url(raw)
