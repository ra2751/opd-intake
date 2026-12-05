"""No-show list "Done" tick (T12 step 2c).

- app.noshow_contacts: one row per high-risk appointment staff have ticked, with the current
  state (contacted true/false) and who changed it last and when. Unticking sets contacted to
  false (app_api never gets DELETE, see test_schema_rules). Every tick and untick is also
  written to the append-only audit log. Kept in the hospital's own schema, not the HIS:
  contacting a patient is a hospital action, not part of the appointment record. The default
  privileges give app_api SELECT, INSERT and UPDATE.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-05
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE app.noshow_contacts ("
        "appointment_id uuid PRIMARY KEY REFERENCES his.appointments (id) ON DELETE CASCADE, "
        "contacted boolean NOT NULL, changed_at timestamptz NOT NULL DEFAULT now(), "
        "changed_by text NOT NULL, role text NOT NULL)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE app.noshow_contacts")
