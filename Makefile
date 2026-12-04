# Shortcuts. Migrations, seed and tests use the local Docker database by default (CLAUDE.md §2, rule 10).
# Supabase is used only with MIGRATE_TARGET=supabase, and never for downgrades.
API := services/api

.PHONY: db test check migrate seed run runtime-role demo-day eval eval-real noshow-train noshow-score mark-no-shows learning-export

db:
	docker compose up -d --wait

test: db
	cd $(API) && uv run pytest

check: test
	cd $(API) && uv run ruff check . && uv run ruff check ../../data --config pyproject.toml && uv run mypy app tests

migrate: db
	cd $(API) && uv run alembic upgrade head

seed: migrate
	PYTHONPATH=$(API) uv run --project $(API) python -m data.generators.seed --seed 42

run: runtime-role
	cd $(API) && uv run uvicorn app.main:app --reload

# Give the app_runtime login role a fresh password on the LOCAL database and write
# RUNTIME_DATABASE_URL to .env (value never printed). Rerun after the container restarts.
runtime-role: migrate
	cd $(API) && uv run python -m app.db.runtime_role

# A realistic OPD morning for demos and walkthroughs (LOCAL database only): clears every local
# intake session, then seeds 21 synthetic patients across all 8 clinics (app/demo_day.py).
demo-day: migrate
	cd $(API) && uv run python -m app.demo_day

# T9 eval suite on the LOCAL database. `eval` uses a scripted provider (no cost); `eval-real`
# makes paid calls (about Rs 15, capped at Rs 40) and writes the report to evals/reports/.
eval: runtime-role
	cd $(API) && uv run python -m app.evals.run

eval-real: runtime-role
	cd $(API) && uv run python -m app.evals.run --real --confirm-real-calls --max-cost-inr 40

# T10 no-show model, on the LOCAL database (MIGRATE_TARGET=supabase for Supabase). Training saves
# every model; it is switched in only if it passes the release gate (app/ml/gate.py).
noshow-train: migrate
	cd $(API) && uv run python -m app.ml.train --as-of $${AS_OF:-2026-12-03}

noshow-score: migrate
	cd $(API) && uv run python -m app.ml.score

mark-no-shows: migrate
	cd $(API) && uv run python -m app.jobs.mark_no_shows

# T10b: reviewed learning-queue cases -> data/golden_set/candidates/ (not the golden set).
# Approval is a separate, named step: uv run python -m app.learning.export approve ...
learning-export: migrate
	cd $(API) && uv run python -m app.learning.export
