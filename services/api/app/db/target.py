"""Which database a migration run targets.

Default is the local Docker test database (TEST_DATABASE_URL). Supabase (DATABASE_URL) is used
only when MIGRATE_TARGET=supabase is set explicitly in the process environment, never from .env.
Downgrades are refused for Supabase.
"""

from dataclasses import dataclass


class MigrationTargetError(RuntimeError):
    """Raised when the migration target is unknown or the requested operation is not allowed."""


@dataclass(frozen=True)
class MigrationTarget:
    name: str
    url_variable: str


LOCAL = MigrationTarget(name="local", url_variable="TEST_DATABASE_URL")
SUPABASE = MigrationTarget(name="supabase", url_variable="DATABASE_URL")


def resolve_migration_target(migrate_target: str | None, command: str | None) -> MigrationTarget:
    """Pick the target from the MIGRATE_TARGET setting and the Alembic command name."""
    value = (migrate_target or "").strip().lower()
    if value in ("", "local"):
        return LOCAL
    if value == "supabase":
        if command == "downgrade":
            raise MigrationTargetError("Refusing to run a downgrade against Supabase.")
        return SUPABASE
    raise MigrationTargetError(
        f"MIGRATE_TARGET must be 'supabase' or unset (local), not {migrate_target!r}."
    )


def resolve_runtime_target(setting: str | None) -> MigrationTarget:
    """Target for the running API (DB_TARGET). Same rules as migrations, with no downgrade case."""
    return resolve_migration_target(setting, None)
