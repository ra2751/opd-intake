"""Runtime login role, LangGraph checkpoint tables, and intake columns for T8.

- app_runtime: the login role the API uses at runtime. It inherits app_api (DML only, no DDL,
  no DELETE). No password is set here: `make runtime-role` sets one locally and writes
  RUNTIME_DATABASE_URL to .env. Without a password the role cannot log in.
- Schema agent: the LangGraph Postgres checkpointer tables. The runtime role cannot run DDL, so
  the checkpointer's own setup() is never called; its tables are created here, matching
  langgraph-checkpoint-postgres 3.2.1 (all 10 of its migrations applied), and its migration table
  is filled so setup() would be a no-op. app_runtime finds them through its search_path.
- intake_sessions: kiosk token hash, staff-review flag and reason, patient summary, doctor card.
- consent_declines: an anonymous count of declined consents (no session, no patient).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECKPOINTER_MIGRATIONS = 10  # len(BasePostgresSaver.MIGRATIONS) in langgraph-checkpoint-postgres

UPGRADE_STATEMENTS: list[str] = [
    # ---- runtime login role ----
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_runtime') THEN
            CREATE ROLE app_runtime LOGIN INHERIT;
        END IF;
    END
    $$
    """,
    "GRANT app_api TO app_runtime",
    "ALTER ROLE app_runtime SET search_path = agent, public",
    # ---- LangGraph checkpointer ----
    "CREATE SCHEMA agent",
    "CREATE TABLE agent.checkpoint_migrations (v integer PRIMARY KEY)",
    """
    CREATE TABLE agent.checkpoints (
        thread_id text NOT NULL,
        checkpoint_ns text NOT NULL DEFAULT '',
        checkpoint_id text NOT NULL,
        parent_checkpoint_id text,
        type text,
        checkpoint jsonb NOT NULL,
        metadata jsonb NOT NULL DEFAULT '{}',
        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
    )
    """,
    """
    CREATE TABLE agent.checkpoint_blobs (
        thread_id text NOT NULL,
        checkpoint_ns text NOT NULL DEFAULT '',
        channel text NOT NULL,
        version text NOT NULL,
        type text NOT NULL,
        blob bytea,
        PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
    )
    """,
    """
    CREATE TABLE agent.checkpoint_writes (
        thread_id text NOT NULL,
        checkpoint_ns text NOT NULL DEFAULT '',
        checkpoint_id text NOT NULL,
        task_id text NOT NULL,
        idx integer NOT NULL,
        channel text NOT NULL,
        type text,
        blob bytea NOT NULL,
        task_path text NOT NULL DEFAULT '',
        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
    )
    """,
    "CREATE INDEX checkpoints_thread_id_idx ON agent.checkpoints (thread_id)",
    "CREATE INDEX checkpoint_blobs_thread_id_idx ON agent.checkpoint_blobs (thread_id)",
    "CREATE INDEX checkpoint_writes_thread_id_idx ON agent.checkpoint_writes (thread_id)",
    "INSERT INTO agent.checkpoint_migrations (v) "
    f"SELECT generate_series(0, {CHECKPOINTER_MIGRATIONS - 1})",
    "GRANT USAGE ON SCHEMA agent TO app_api",
    "GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA agent TO app_api",
    # ---- intake sessions ----
    """
    ALTER TABLE app.intake_sessions
        ADD COLUMN kiosk_token_hash text,
        ADD COLUMN needs_review boolean NOT NULL DEFAULT false,
        ADD COLUMN review_reason text,
        ADD COLUMN patient_summary text,
        ADD COLUMN doctor_card jsonb
    """,
    # Anonymous: no session id, no patient reference, only when it happened.
    """
    CREATE TABLE app.consent_declines (
        id bigserial PRIMARY KEY,
        at timestamptz NOT NULL DEFAULT now()
    )
    """,
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DROP TABLE app.consent_declines",
    """
    ALTER TABLE app.intake_sessions
        DROP COLUMN doctor_card,
        DROP COLUMN patient_summary,
        DROP COLUMN review_reason,
        DROP COLUMN needs_review,
        DROP COLUMN kiosk_token_hash
    """,
    "DROP SCHEMA agent CASCADE",
    "REVOKE app_api FROM app_runtime",
    "DROP ROLE IF EXISTS app_runtime",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
