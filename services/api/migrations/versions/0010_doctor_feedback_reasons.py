"""Doctor feedback reasons (T12): one-tap reason on a thumbs-down, the doctor's clinic label,
and high priority in the learning queue for "should have been urgent or emergency".

- app.doctor_feedback.verdict: 'up' | 'down' (the thumbs). A thumbs-down needs a reason_code:
  wrong_clinic | summary_wrong | questions_not_useful | should_be_urgent | other.
  wrong_clinic also needs correct_target (the doctor's label; one of the 8 routing targets,
  checked by the API). `reason` stays the optional note (max 300, PII-redacted on save).
  `right_clinic` is kept and now means "the doctor did not say the clinic was wrong".
- Earlier rows (T10b) were a "right clinic?" no, so they become verdict 'down', wrong_clinic.
- app.learning_queue: every thumbs-down queues the session; "should have been urgent or
  emergency" also adds its own reason and sets priority 'high' (listed first). New columns at
  the end: priority, doctor_reason, doctor_label, doctor_note (latest thumbs-down).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DOCTOR_REASONS = (
    "'wrong_clinic', 'summary_wrong', 'questions_not_useful', 'should_be_urgent', 'other'"
)

# The queue reasons. Keep in step with app/learning/queue.py (a test checks both).
LEARNING_QUEUE_VIEW = """
CREATE OR REPLACE VIEW app.learning_queue AS
WITH reasons AS (
    SELECT s.id AS session_id, 'staff_override' AS reason
    FROM app.intake_sessions s
    WHERE s.final_target IS NOT NULL AND s.suggested_target IS NOT NULL
      AND s.final_target <> s.suggested_target
    UNION ALL
    SELECT f.session_id, 'doctor_thumbs_down' FROM app.doctor_feedback f WHERE f.verdict = 'down'
    UNION ALL
    SELECT f.session_id, 'doctor_should_be_urgent'
    FROM app.doctor_feedback f WHERE f.reason_code = 'should_be_urgent'
    UNION ALL
    SELECT s.id, 'low_confidence' FROM app.intake_sessions s WHERE s.confidence < 0.70
    UNION ALL
    SELECT t.session_id, 'not_sure_answers'
    FROM app.intake_turns t
    WHERE t.answer = 'Not sure'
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
       v.exported_at,
       CASE WHEN bool_or(r.reason = 'doctor_should_be_urgent') THEN 'high' ELSE 'normal' END
           AS priority,
       d.reason_code AS doctor_reason,
       d.correct_target AS doctor_label,
       d.reason AS doctor_note
FROM reasons r
JOIN app.intake_sessions s ON s.id = r.session_id
LEFT JOIN app.learning_reviews v ON v.session_id = s.id
LEFT JOIN LATERAL (
    SELECT f.reason_code, f.correct_target, f.reason
    FROM app.doctor_feedback f
    WHERE f.session_id = s.id AND f.verdict = 'down'
    ORDER BY f.at DESC, f.id DESC
    LIMIT 1
) d ON true
WHERE NOT s.is_test
GROUP BY s.id, v.session_id, d.reason_code, d.correct_target, d.reason
"""

UPGRADE_STATEMENTS: list[str] = [
    """
    ALTER TABLE app.doctor_feedback
        ADD COLUMN verdict text,
        ADD COLUMN reason_code text,
        ADD COLUMN correct_target text
    """,
    "UPDATE app.doctor_feedback SET verdict = CASE WHEN right_clinic THEN 'up' ELSE 'down' END, "
    "reason_code = CASE WHEN right_clinic THEN NULL ELSE 'wrong_clinic' END",
    "ALTER TABLE app.doctor_feedback ALTER COLUMN verdict SET NOT NULL",
    "ALTER TABLE app.doctor_feedback ADD CONSTRAINT ck_doctor_feedback_verdict "
    "CHECK (verdict IN ('up', 'down'))",
    f"ALTER TABLE app.doctor_feedback ADD CONSTRAINT ck_doctor_feedback_reason_code "
    f"CHECK (reason_code IN ({DOCTOR_REASONS}))",
    # A thumbs-down always has a reason; a thumbs-up never does.
    "ALTER TABLE app.doctor_feedback ADD CONSTRAINT ck_doctor_feedback_down_has_reason "
    "CHECK ((verdict = 'down') = (reason_code IS NOT NULL))",
    "ALTER TABLE app.doctor_feedback ADD CONSTRAINT ck_doctor_feedback_label_only_wrong_clinic "
    "CHECK (correct_target IS NULL OR reason_code = 'wrong_clinic')",
    LEARNING_QUEUE_VIEW,
]


def _view_0009() -> str:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).with_name("0009_test_sessions_and_not_sure_rule.py")
    spec = importlib.util.spec_from_file_location("migration_0009", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module.LEARNING_QUEUE_VIEW)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP VIEW app.learning_queue")
    op.execute(_view_0009())
    op.execute("GRANT SELECT ON app.learning_queue TO app_api")
    for name in (
        "ck_doctor_feedback_label_only_wrong_clinic",
        "ck_doctor_feedback_down_has_reason",
        "ck_doctor_feedback_reason_code",
        "ck_doctor_feedback_verdict",
    ):
        op.execute(f"ALTER TABLE app.doctor_feedback DROP CONSTRAINT {name}")
    op.execute(
        "ALTER TABLE app.doctor_feedback DROP COLUMN correct_target, DROP COLUMN reason_code, "
        "DROP COLUMN verdict"
    )
