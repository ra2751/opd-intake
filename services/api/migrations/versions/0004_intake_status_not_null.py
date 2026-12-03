"""intake_sessions.status: NOT NULL with default 'started'.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("UPDATE app.intake_sessions SET status = 'started' WHERE status IS NULL")
    op.execute("ALTER TABLE app.intake_sessions ALTER COLUMN status SET DEFAULT 'started'")
    op.execute("ALTER TABLE app.intake_sessions ALTER COLUMN status SET NOT NULL")


def downgrade() -> None:
    op.execute("ALTER TABLE app.intake_sessions ALTER COLUMN status DROP NOT NULL")
    op.execute("ALTER TABLE app.intake_sessions ALTER COLUMN status DROP DEFAULT")
