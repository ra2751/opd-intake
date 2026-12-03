"""Let the migrating role SET ROLE app_api, so the append-only rule can be tested as that role.

Membership only: it changes no privileges. Runtime connections use their own login role.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("GRANT app_api TO CURRENT_USER")


def downgrade() -> None:
    op.execute("REVOKE app_api FROM CURRENT_USER")
