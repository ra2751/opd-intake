"""Manager console (T12 Part B, Sections 4-6).

- app.reference_values: the few numbers the dashboards compare against that the system cannot
  measure itself, each with a note and a `simulated` flag (shown as "Simulated" on screen):
  the OPD fee per visit (to compare AI cost with) and the doctor's minutes per consult before
  the kiosk (a demo assumption, not measured).
- app.intake_sessions.simulated and app.staff_feedback.simulated: rows written by a seeding
  script (`make demo-day`), never by the kiosk or a staff member. Any dashboard value that uses
  one is labelled "Simulated". staff_feedback also gets actor_id (who rated the tool).
- app.settings.active_model: the default was a placeholder from T1; it now names the pinned
  primary model. The admin model switch chooses which of the two configured models goes first.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRIMARY_MODEL = "anthropic/claude-haiku-5-5"


def upgrade() -> None:
    op.execute(
        "CREATE TABLE app.reference_values ("
        "key text PRIMARY KEY CHECK (key ~ '^[a-z0-9_]{1,64}$'), "
        "value double precision NOT NULL, unit text NOT NULL, note text NOT NULL, "
        "simulated boolean NOT NULL)"
    )
    op.execute(
        "INSERT INTO app.reference_values (key, value, unit, note, simulated) VALUES "
        "('opd_fee_inr', 10, 'INR', 'Kiosk OPD registration fee per visit', false), "
        "('consult_minutes_baseline', 12, 'minutes', "
        "'Doctor minutes per consult before the kiosk: a demo assumption, not measured', true)"
    )
    op.execute("GRANT SELECT ON app.reference_values TO app_api")
    op.execute(
        "ALTER TABLE app.intake_sessions ADD COLUMN simulated boolean NOT NULL DEFAULT false"
    )
    op.execute(
        "ALTER TABLE app.staff_feedback ADD COLUMN simulated boolean NOT NULL DEFAULT false, "
        "ADD COLUMN actor_id text"
    )
    op.execute(f"ALTER TABLE app.settings ALTER COLUMN active_model SET DEFAULT '{PRIMARY_MODEL}'")
    op.execute(
        f"UPDATE app.settings SET active_model = '{PRIMARY_MODEL}' "
        "WHERE active_model = 'gemini/gemini-flash'"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE app.settings ALTER COLUMN active_model SET DEFAULT 'gemini/gemini-flash'"
    )
    op.execute("ALTER TABLE app.staff_feedback DROP COLUMN actor_id, DROP COLUMN simulated")
    op.execute("ALTER TABLE app.intake_sessions DROP COLUMN simulated")
    op.execute("DROP TABLE app.reference_values")
