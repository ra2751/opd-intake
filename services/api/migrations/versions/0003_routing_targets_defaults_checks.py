"""Routing targets in his.departments, default privileges for app_api, named CHECK constraints.

- Neurology is a department, not a target. The 8 routing targets are General Medicine,
  Orthopedics, Cardiology and Neurology's 5 sub-specialties. General Medicine is the fallback.
- New tables in app and his grant SELECT, INSERT, UPDATE to app_api (never DELETE). DELETE is
  revoked from existing tables to match; audit_log stays append-only.
- Status and channel values are pinned by named CHECK constraints.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APPOINTMENT_STATUSES = "'booked', 'arrived', 'no_show', 'completed', 'cancelled'"
APPOINTMENT_CHANNELS = "'pre_booked', 'walk_in'"
INTAKE_STATUSES = (
    "'started', 'consented', 'in_progress', 'emergency', 'awaiting_confirmation', "
    "'booked', 'abandoned'"
)
STAFF_DECISIONS = "'accepted', 'overridden'"

# (code, name) for Neurology's sub-specialty routing targets.
NEURO_TARGETS = [
    ("NEURO_STROKE", "Stroke"),
    ("NEURO_EPILEPSY", "Epilepsy"),
    ("NEURO_MOVEMENT", "Movement disorders"),
    ("NEURO_HEADACHE", "Headache & migraine"),
    ("NEURO_NEUROMUSCULAR", "Neuromuscular & spine"),
]

UPGRADE_STATEMENTS: list[str] = [
    # ---- routing targets ----
    """
    ALTER TABLE his.departments
        ADD COLUMN parent_id uuid REFERENCES his.departments (id),
        ADD COLUMN is_routing_target boolean NOT NULL DEFAULT false
    """,
    """
    INSERT INTO his.departments (code, name, is_routing_target) VALUES
        ('GM', 'General Medicine', true),
        ('ORTHO', 'Orthopedics', true),
        ('CARDIO', 'Cardiology', true),
        ('NEURO', 'Neurology', false)
    """,
    "INSERT INTO his.departments (code, name, parent_id, is_routing_target) "
    "SELECT v.code, v.name, p.id, true "
    "FROM (VALUES "
    + ", ".join(f"('{code}', '{name}')" for code, name in NEURO_TARGETS)
    + ") AS v(code, name) JOIN his.departments p ON p.code = 'NEURO'",
    # ---- appointment CHECKs: same values, now named ----
    "ALTER TABLE his.appointments DROP CONSTRAINT appointments_status_check",
    "ALTER TABLE his.appointments DROP CONSTRAINT appointments_channel_check",
    f"ALTER TABLE his.appointments ADD CONSTRAINT ck_appointments_status "
    f"CHECK (status IN ({APPOINTMENT_STATUSES}))",
    f"ALTER TABLE his.appointments ADD CONSTRAINT ck_appointments_channel "
    f"CHECK (channel IN ({APPOINTMENT_CHANNELS}))",
    # ---- intake session status and staff decision ----
    f"ALTER TABLE app.intake_sessions ADD CONSTRAINT ck_intake_sessions_status "
    f"CHECK (status IN ({INTAKE_STATUSES}))",
    "ALTER TABLE app.intake_sessions ADD COLUMN decision text",
    f"ALTER TABLE app.intake_sessions ADD CONSTRAINT ck_intake_sessions_decision "
    f"CHECK (decision IN ({STAFF_DECISIONS}))",
    # ---- privileges: existing tables lose DELETE; new tables get SELECT, INSERT, UPDATE ----
    "REVOKE DELETE ON ALL TABLES IN SCHEMA his, app FROM app_api",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA his GRANT SELECT, INSERT, UPDATE ON TABLES TO app_api",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA app GRANT SELECT, INSERT, UPDATE ON TABLES TO app_api",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA his GRANT USAGE, SELECT ON SEQUENCES TO app_api",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA app GRANT USAGE, SELECT ON SEQUENCES TO app_api",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "ALTER DEFAULT PRIVILEGES IN SCHEMA his REVOKE USAGE, SELECT ON SEQUENCES FROM app_api",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA app REVOKE USAGE, SELECT ON SEQUENCES FROM app_api",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA his REVOKE SELECT, INSERT, UPDATE ON TABLES FROM app_api",
    "ALTER DEFAULT PRIVILEGES IN SCHEMA app REVOKE SELECT, INSERT, UPDATE ON TABLES FROM app_api",
    "GRANT DELETE ON ALL TABLES IN SCHEMA his, app TO app_api",
    "REVOKE DELETE ON app.audit_log FROM app_api",
    "ALTER TABLE app.intake_sessions DROP CONSTRAINT ck_intake_sessions_decision",
    "ALTER TABLE app.intake_sessions DROP COLUMN decision",
    "ALTER TABLE app.intake_sessions DROP CONSTRAINT ck_intake_sessions_status",
    "ALTER TABLE his.appointments DROP CONSTRAINT ck_appointments_channel",
    "ALTER TABLE his.appointments DROP CONSTRAINT ck_appointments_status",
    f"ALTER TABLE his.appointments ADD CONSTRAINT appointments_status_check "
    f"CHECK (status IN ({APPOINTMENT_STATUSES}))",
    f"ALTER TABLE his.appointments ADD CONSTRAINT appointments_channel_check "
    f"CHECK (channel IN ({APPOINTMENT_CHANNELS}))",
    "DELETE FROM his.departments WHERE parent_id IS NOT NULL",
    "DELETE FROM his.departments WHERE code IN ('GM', 'ORTHO', 'CARDIO', 'NEURO')",
    "ALTER TABLE his.departments DROP COLUMN is_routing_target, DROP COLUMN parent_id",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
