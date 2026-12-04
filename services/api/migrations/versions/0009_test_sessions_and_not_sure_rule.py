"""Test-traffic flag on sessions, and the learning queue counts only real "Not sure" answers.

- intake_sessions.is_test: true for sessions made by the eval suite, the demo script and the
  integration tests (set in code by `create_app(test_traffic=True)`; the kiosk API cannot set it).
  Test sessions are left out of the learning queue, KPIs and governance panels; the governance
  tab shows them only as a separate "test traffic" count (T12).
- app.learning_queue: "Did not check" is a normal answer, not uncertainty, so only "Not sure"
  counts toward the 2+ rule; test sessions are excluded.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The queue reasons. Keep in step with app/learning/queue.py (a test checks both).
LEARNING_QUEUE_VIEW = """
CREATE OR REPLACE VIEW app.learning_queue AS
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
       v.exported_at
FROM reasons r
JOIN app.intake_sessions s ON s.id = r.session_id
LEFT JOIN app.learning_reviews v ON v.session_id = s.id
WHERE NOT s.is_test
GROUP BY s.id, v.session_id
"""

UPGRADE_STATEMENTS: list[str] = [
    "ALTER TABLE app.intake_sessions ADD COLUMN is_test boolean NOT NULL DEFAULT false",
    LEARNING_QUEUE_VIEW,
]


def _view_0008() -> str:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).with_name("0008_noshow_model_and_learning_loop.py")
    spec = importlib.util.spec_from_file_location("migration_0008", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module.LEARNING_QUEUE_VIEW)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP VIEW app.learning_queue")
    op.execute(_view_0008())
    op.execute("GRANT SELECT ON app.learning_queue TO app_api")
    op.execute("ALTER TABLE app.intake_sessions DROP COLUMN is_test")
