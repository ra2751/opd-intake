"""Alert workflow, doctor call-in and kiosk location (T12 Part B).

- app.red_flag_events: acknowledged_at / acknowledged_by ("staff on the way") and resolved_at /
  resolved_by. A resolved alert leaves the active list; it must be acknowledged first.
- app.intake_sessions: kiosk_id (which kiosk the patient used; the location name comes from the
  KIOSK_LOCATIONS setting), and the doctor's call_in -> seen steps (called_in_at / called_in_by,
  seen_at / seen_by). Seen ends the patient's place in the doctor's queue.

Every change is made by an audited API action (app.audit_log), never by this migration.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.red_flag_events "
        "ADD COLUMN acknowledged_at timestamptz, ADD COLUMN acknowledged_by text, "
        "ADD COLUMN resolved_at timestamptz, ADD COLUMN resolved_by text, "
        "ADD CONSTRAINT ck_red_flag_events_resolved_after_ack "
        "CHECK (resolved_at IS NULL OR acknowledged_at IS NOT NULL)"
    )
    op.execute(
        "ALTER TABLE app.intake_sessions "
        "ADD COLUMN kiosk_id text CHECK (kiosk_id ~ '^[a-z0-9-]{1,32}$'), "
        "ADD COLUMN called_in_at timestamptz, ADD COLUMN called_in_by text, "
        "ADD COLUMN seen_at timestamptz, ADD COLUMN seen_by text, "
        "ADD CONSTRAINT ck_intake_sessions_seen_after_call_in "
        "CHECK (seen_at IS NULL OR called_in_at IS NOT NULL)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE app.intake_sessions DROP CONSTRAINT ck_intake_sessions_seen_after_call_in, "
        "DROP COLUMN seen_by, DROP COLUMN seen_at, DROP COLUMN called_in_by, "
        "DROP COLUMN called_in_at, DROP COLUMN kiosk_id"
    )
    op.execute(
        "ALTER TABLE app.red_flag_events DROP CONSTRAINT ck_red_flag_events_resolved_after_ack, "
        "DROP COLUMN resolved_by, DROP COLUMN resolved_at, DROP COLUMN acknowledged_by, "
        "DROP COLUMN acknowledged_at"
    )
