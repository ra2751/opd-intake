"""No-show model (T10) and the controlled learning loop (T10b).

- his.appointments: arrived_at (set at check-in), and the no-show risk score with the model
  version and its top reasons. The score is used only to add reminders, never to deny care.
- app.noshow_models: every trained model with its metrics and release-gate result. Only a model
  that passed the gate can be active; at most one is active.
- app.doctor_feedback: "Right clinic?" thumbs up/down from the doctor card.
- red_flag_events: staff can mark an alert as a false alarm (feeds the learning queue only; a
  rule is never loosened automatically).
- app.learning_reviews: a reviewer's correct clinic and note for a queued session.
- app.learning_queue (view): sessions to review, each with the reasons it entered the queue.
  Status is "pending" until a learning_reviews row exists.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The queue reasons. Keep in step with app/learning/queue.py (a test checks both).
LEARNING_QUEUE_VIEW = """
CREATE VIEW app.learning_queue AS
WITH reasons AS (
    SELECT s.id AS session_id, 'staff_override' AS reason
    FROM app.intake_sessions s
    WHERE s.final_target IS NOT NULL AND s.suggested_target IS NOT NULL
      AND s.final_target <> s.suggested_target
    UNION ALL
    SELECT f.session_id, 'doctor_thumbs_down' FROM app.doctor_feedback f WHERE NOT f.right_clinic
    UNION ALL
    SELECT s.id, 'low_confidence' FROM app.intake_sessions s WHERE s.confidence < 0.70
    UNION ALL
    SELECT t.session_id, 'not_sure_answers'
    FROM app.intake_turns t
    WHERE t.answer IN ('Not sure', 'Did not check')
    GROUP BY t.session_id
    HAVING count(*) >= 2
    UNION ALL
    SELECT e.session_id, 'red_flag_false_alarm' FROM app.red_flag_events e WHERE e.false_alarm
    UNION ALL
    SELECT e.session_id, 'unsure_danger_sign'
    FROM app.red_flag_events e WHERE e.rule_id = 'UNSURE-DANGER-SIGN'
)
SELECT s.id AS session_id,
       s.created_at,
       array_agg(DISTINCT r.reason ORDER BY r.reason) AS reasons,
       s.suggested_target,
       s.confidence,
       s.final_target,
       s.override_reason,
       COALESCE(v.status, 'pending') AS status,
       v.correct_target,
       v.note,
       v.reviewed_by,
       v.reviewed_at,
       v.exported_at
FROM reasons r
JOIN app.intake_sessions s ON s.id = r.session_id
LEFT JOIN app.learning_reviews v ON v.session_id = s.id
GROUP BY s.id, v.session_id
"""

UPGRADE_STATEMENTS: list[str] = [
    # ---- no-show model (T10) ----
    """
    ALTER TABLE his.appointments
        ADD COLUMN arrived_at timestamptz,
        ADD COLUMN noshow_risk double precision CHECK (noshow_risk BETWEEN 0 AND 1),
        ADD COLUMN noshow_model_version text,
        ADD COLUMN noshow_reasons jsonb,
        ADD COLUMN noshow_scored_at timestamptz
    """,
    "CREATE INDEX appointments_booked_slot_start ON his.appointments (slot_start) "
    "WHERE status = 'booked'",
    """
    CREATE TABLE app.noshow_models (
        id bigserial PRIMARY KEY,
        version text NOT NULL UNIQUE,
        trained_at timestamptz NOT NULL DEFAULT now(),
        data_cutoff date NOT NULL,
        train_rows integer NOT NULL CHECK (train_rows >= 0),
        test_rows integer NOT NULL CHECK (test_rows >= 0),
        params jsonb NOT NULL,
        metrics jsonb NOT NULL,
        gate jsonb NOT NULL,
        passed_gate boolean NOT NULL,
        active boolean NOT NULL DEFAULT false,
        activated_at timestamptz,
        CHECK (NOT active OR passed_gate)
    )
    """,
    "CREATE UNIQUE INDEX noshow_models_one_active ON app.noshow_models (active) WHERE active",
    # ---- learning loop (T10b) ----
    """
    CREATE TABLE app.doctor_feedback (
        id bigserial PRIMARY KEY,
        at timestamptz NOT NULL DEFAULT now(),
        session_id uuid NOT NULL REFERENCES app.intake_sessions (id),
        actor_id text NOT NULL,
        role text NOT NULL,
        right_clinic boolean NOT NULL,
        reason text CHECK (char_length(reason) <= 300)
    )
    """,
    "CREATE INDEX doctor_feedback_session ON app.doctor_feedback (session_id)",
    """
    ALTER TABLE app.red_flag_events
        ADD COLUMN false_alarm boolean NOT NULL DEFAULT false,
        ADD COLUMN false_alarm_by text,
        ADD COLUMN false_alarm_at timestamptz,
        ADD COLUMN false_alarm_reason text CHECK (char_length(false_alarm_reason) <= 300)
    """,
    """
    CREATE TABLE app.learning_reviews (
        session_id uuid PRIMARY KEY REFERENCES app.intake_sessions (id),
        status text NOT NULL DEFAULT 'reviewed' CHECK (status IN ('pending', 'reviewed')),
        correct_target text NOT NULL,
        note text CHECK (char_length(note) <= 500),
        reviewed_by text NOT NULL,
        reviewer_role text NOT NULL,
        reviewed_at timestamptz NOT NULL DEFAULT now(),
        exported_at timestamptz
    )
    """,
    LEARNING_QUEUE_VIEW,
    # Default privileges (migration 0003) already give app_api SELECT, INSERT, UPDATE on new
    # tables; stated here so the grants are visible. Never DELETE.
    "GRANT SELECT, INSERT, UPDATE ON app.noshow_models, app.doctor_feedback, "
    "app.learning_reviews TO app_api",
    "GRANT SELECT ON app.learning_queue TO app_api",
    "GRANT USAGE, SELECT ON SEQUENCE app.noshow_models_id_seq, app.doctor_feedback_id_seq "
    "TO app_api",
]

DOWNGRADE_STATEMENTS: list[str] = [
    "DROP VIEW app.learning_queue",
    "DROP TABLE app.learning_reviews",
    """
    ALTER TABLE app.red_flag_events
        DROP COLUMN false_alarm_reason,
        DROP COLUMN false_alarm_at,
        DROP COLUMN false_alarm_by,
        DROP COLUMN false_alarm
    """,
    "DROP TABLE app.doctor_feedback",
    "DROP TABLE app.noshow_models",
    "DROP INDEX his.appointments_booked_slot_start",
    """
    ALTER TABLE his.appointments
        DROP COLUMN noshow_scored_at,
        DROP COLUMN noshow_reasons,
        DROP COLUMN noshow_model_version,
        DROP COLUMN noshow_risk,
        DROP COLUMN arrived_at
    """,
]


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
