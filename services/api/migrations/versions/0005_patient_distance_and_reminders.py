"""Features for the no-show model: patient distance band and appointment reminder flag.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE his.patients ADD COLUMN distance_band text "
        "CHECK (distance_band IN ('near', 'mid', 'far'))"
    )
    op.execute(
        "ALTER TABLE his.appointments ADD COLUMN reminder_sent boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE his.appointments DROP COLUMN reminder_sent")
    op.execute("ALTER TABLE his.patients DROP COLUMN distance_band")
