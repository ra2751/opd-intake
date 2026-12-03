"""Create the his (simulated HIS) and app schemas, their tables, and the app_api role.

Revision ID: 0001
Revises:
Create Date: 2026-12-03
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: list[str] = [
    "CREATE SCHEMA IF NOT EXISTS his",
    "CREATE SCHEMA IF NOT EXISTS app",
    # ---- schema his: simulated HIS (FHIR R4-style), reached by the API only over HTTP ----
    """
    CREATE TABLE his.departments (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        code text NOT NULL UNIQUE,
        name text NOT NULL
    )
    """,
    """
    CREATE TABLE his.practitioners (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        department_id uuid NOT NULL REFERENCES his.departments (id),
        name text NOT NULL,
        active boolean NOT NULL DEFAULT true
    )
    """,
    """
    CREATE TABLE his.patients (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        phone text NOT NULL UNIQUE,
        name text NOT NULL,
        age smallint CHECK (age BETWEEN 0 AND 130),
        sex text CHECK (sex IN ('female', 'male', 'other')),
        locality text,
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE his.slots (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        practitioner_id uuid NOT NULL REFERENCES his.practitioners (id),
        start_at timestamptz NOT NULL,
        end_at timestamptz NOT NULL,
        CHECK (end_at > start_at),
        UNIQUE (practitioner_id, start_at)
    )
    """,
    """
    CREATE TABLE his.appointments (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        slot_id uuid NOT NULL REFERENCES his.slots (id),
        patient_id uuid NOT NULL REFERENCES his.patients (id),
        status text NOT NULL DEFAULT 'booked'
            CHECK (status IN ('booked', 'arrived', 'no_show', 'completed', 'cancelled')),
        channel text NOT NULL CHECK (channel IN ('pre_booked', 'walk_in')),
        booked_at timestamptz NOT NULL DEFAULT now(),
        slot_start timestamptz NOT NULL
    )
    """,
    # A slot can hold one live appointment; a cancelled booking frees it again.
    """
    CREATE UNIQUE INDEX appointments_one_live_per_slot
        ON his.appointments (slot_id)
        WHERE status <> 'cancelled'
    """,
    # ---- schema app: agent, governance and audit ----
    """
    CREATE TABLE app.intake_sessions (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        patient_ref text,
        consent_at timestamptz,
        status text,
        suggested_target text,
        confidence double precision CHECK (confidence BETWEEN 0 AND 1),
        top2 jsonb,
        final_target text,
        decided_by text,
        override_reason text,
        token_no text,
        slot_id uuid,
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE app.intake_turns (
        session_id uuid NOT NULL REFERENCES app.intake_sessions (id),
        n integer NOT NULL CHECK (n >= 1),
        question_id text,
        question_text text,
        answer text,
        PRIMARY KEY (session_id, n)
    )
    """,
    """
    CREATE TABLE app.red_flag_events (
        id bigserial PRIMARY KEY,
        session_id uuid NOT NULL REFERENCES app.intake_sessions (id),
        rule_id text NOT NULL,
        matched_text text NOT NULL,
        alerted_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE app.ai_session_metrics (
        session_id uuid PRIMARY KEY REFERENCES app.intake_sessions (id),
        model text,
        llm_calls integer NOT NULL DEFAULT 0 CHECK (llm_calls >= 0),
        tokens_in integer NOT NULL DEFAULT 0 CHECK (tokens_in >= 0),
        tokens_out integer NOT NULL DEFAULT 0 CHECK (tokens_out >= 0),
        cost_inr numeric(12, 4) NOT NULL DEFAULT 0 CHECK (cost_inr >= 0),
        latency_ms_max integer,
        questions_asked integer NOT NULL DEFAULT 0 CHECK (questions_asked >= 0),
        cap_hit boolean NOT NULL DEFAULT false,
        fallback_used boolean NOT NULL DEFAULT false,
        prompt_version text,
        rules_version text
    )
    """,
    """
    CREATE TABLE app.audit_log (
        id bigserial PRIMARY KEY,
        at timestamptz NOT NULL DEFAULT now(),
        actor_id text,
        role text,
        action text NOT NULL,
        entity text NOT NULL,
        entity_id text,
        before jsonb,
        after jsonb
    )
    """,
    # Append-only, enforced in the database even for the table owner: row-level and statement-level.
    """
    CREATE FUNCTION app.audit_log_block_change() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'app.audit_log is append-only: % is not allowed', TG_OP
            USING ERRCODE = 'insufficient_privilege';
    END;
    $$
    """,
    """
    CREATE TRIGGER audit_log_no_update_delete
        BEFORE UPDATE OR DELETE ON app.audit_log
        FOR EACH ROW EXECUTE FUNCTION app.audit_log_block_change()
    """,
    """
    CREATE TRIGGER audit_log_no_truncate
        BEFORE TRUNCATE ON app.audit_log
        FOR EACH STATEMENT EXECUTE FUNCTION app.audit_log_block_change()
    """,
    """
    CREATE TABLE app.staff_feedback (
        id bigserial PRIMARY KEY,
        at timestamptz NOT NULL DEFAULT now(),
        role text,
        score smallint NOT NULL CHECK (score BETWEEN 1 AND 5),
        comment text
    )
    """,
    """
    CREATE TABLE app.eval_runs (
        id bigserial PRIMARY KEY,
        at timestamptz NOT NULL DEFAULT now(),
        git_sha text,
        metric text NOT NULL,
        value double precision NOT NULL,
        threshold double precision NOT NULL,
        passed boolean NOT NULL
    )
    """,
    """
    CREATE TABLE app.settings (
        id smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
        kill_switch boolean NOT NULL DEFAULT false,
        active_model text NOT NULL DEFAULT 'gemini/gemini-flash'
    )
    """,
    "INSERT INTO app.settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING",
    # ---- runtime role: no ownership, no DDL, DML only ----
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_api') THEN
            CREATE ROLE app_api NOLOGIN;
        END IF;
    END
    $$
    """,
    "GRANT USAGE ON SCHEMA his, app TO app_api",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA his TO app_api",
    "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app TO app_api",
    "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA his, app TO app_api",
    "REVOKE UPDATE, DELETE, TRUNCATE ON app.audit_log FROM app_api",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DROP SCHEMA IF EXISTS app CASCADE",
    "DROP SCHEMA IF EXISTS his CASCADE",
    "DROP FUNCTION IF EXISTS app.audit_log_block_change()",
    "DROP ROLE IF EXISTS app_api",
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
