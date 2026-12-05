# OPD Intake & Routing System

A kiosk-based AI intake agent for a fictitious multi-specialty hospital in Bengaluru. It collects,
summarises, routes and schedules OPD patients, and integrates with a simulated Hospital Information
System (HIS). All data is synthetic. Patient-facing output is operational only: no diagnosis, no
urgency score, no treatment advice.

The source of truth is `docs/DESIGN.md`. The working summary is `CLAUDE.md`, and the task plan is
`docs/BUILD_PLAN.md`.

## Layout

```
apps/web/        React + Vite + TypeScript app (kiosk, staff console, doctor view)
services/api/    FastAPI service (Python 3.12, uv)
data/            synthetic data generators, question bank, golden set
evals/           eval suites and thresholds
docs/            design, model and governance documents
.github/workflows/  CI (ci.yml)
```

## Governance documents

- [System card](docs/system_card.md): purpose, users, data, how it decides, eval results, limits,
  regulation note, learning loop.
- [Governance controls](docs/governance_controls.md): every control, where it lives in the code and
  how it is tested.
- [Risk register](docs/risk_register.md)
- [Runbook](docs/runbook.md): what to do in an incident, the kill switch, demo-day reset.
- [Consent notice draft](docs/dpdp_consent_text.md) (draft for legal review)
- [Synthetic data sheet](docs/synthetic_data_sheet.md)
- [No-show model card](docs/model_card_noshow.md) and [eval waivers](docs/waivers.md)

## Setup

Copy `.env.example` to `.env` and fill in values locally. Never commit `.env`.

Local test database (integration tests; never Supabase):

```bash
docker compose up -d      # Postgres 17 on 127.0.0.1:5433, tmpfs (data is discarded on down)
```

Backend:

```bash
cd services/api
uv sync
uv run uvicorn app.main:app --reload    # serves http://127.0.0.1:8000/health
uv run pytest
uv run ruff check .
uv run mypy app
```

Frontend:

```bash
cd apps/web
npm install
npm run dev          # http://localhost:5173
npm run lint
npm run typecheck
```

## CI

`.github/workflows/ci.yml` runs ruff, mypy, pytest, eslint and tsc on every push.
