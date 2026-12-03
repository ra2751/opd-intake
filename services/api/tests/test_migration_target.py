"""Migration target selection: local by default; Supabase only when explicit; no downgrade there."""

import pytest

from app.db.target import LOCAL, SUPABASE, MigrationTargetError, resolve_migration_target


@pytest.mark.parametrize("setting", [None, "", "  ", "local", "LOCAL"])
def test_default_and_local_settings_target_the_test_database(setting: str | None) -> None:
    for command in ("upgrade", "downgrade", None):
        assert resolve_migration_target(setting, command) == LOCAL


def test_supabase_is_used_only_when_explicit_for_upgrade() -> None:
    assert resolve_migration_target("supabase", "upgrade") == SUPABASE
    assert resolve_migration_target("Supabase", None) == SUPABASE


def test_downgrade_against_supabase_is_refused() -> None:
    with pytest.raises(MigrationTargetError, match="downgrade"):
        resolve_migration_target("supabase", "downgrade")


@pytest.mark.parametrize("setting", ["prod", "supabase-prod", "true"])
def test_unknown_targets_are_refused(setting: str) -> None:
    with pytest.raises(MigrationTargetError):
        resolve_migration_target(setting, "upgrade")
