"""Store ai_session_metrics.cost_inr with 6 decimal places.

A single cheap LLM call costs well under 0.0001 rupees (for example 0.000939), which numeric(12,4)
rounded away. numeric(14,6) keeps 6 decimals and the same 8 digits before the decimal point.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.ai_session_metrics ALTER COLUMN cost_inr TYPE numeric(14, 6)")


def downgrade() -> None:
    # Rounds stored values back to 4 decimals. Never run against Supabase (CLAUDE.md rule 10).
    op.execute("ALTER TABLE app.ai_session_metrics ALTER COLUMN cost_inr TYPE numeric(12, 4)")
