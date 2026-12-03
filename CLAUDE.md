# CLAUDE.md — OPD Intake & Routing System

You are building a demo-grade, production-shaped AI system for a prospective employer.
Read this file fully before every task. The design document (docs/DESIGN.md, exported from the
team's design doc) is the source of truth; this file is the working summary.

## 1. What we are building

A kiosk-based AI intake agent for one fictitious multi-specialty private hospital in Bengaluru.
It **collects, summarises, routes and schedules** OPD patients and integrates with a
**simulated Hospital Information System (HIS)**.

- Users: Patient (kiosk), Front desk / nurse and OPD manager (one combined console: live queue with override, KPIs, AI Governance tab), Doctor (doctor view).
- Scope cuts for the Sun 6 Dec deadline: English only (i18n structure kept), staff console merged into the manager view, governance tab = cost, quality, safety + kill switch.
- Scope: 4 departments, 8 routing targets:
  General Medicine, Orthopedics, Cardiology, Neurology → {Stroke, Epilepsy, Movement disorders, Headache & migraine, Neuromuscular & spine}.
- All data is synthetic. No real patient data, ever.

## 2. Non-negotiable rules (read twice)

1. **Strictly operational.** Never generate a diagnosis, likely condition, urgency score or treatment advice. No field named or meaning `diagnosis`, `assessment`, `likely_condition`, `urgency` may exist in any schema, prompt or UI. The clinical module exists only as a disabled feature flag `CLINICAL_MODULE_ENABLED=false` with an empty interface.
2. **Red-flag checks are deterministic code**, never the LLM. Rules live in `services/api/app/safety/red_flags.yaml`, are versioned, and run on every answer *before* the next LLM call.
3. **Human confirms routing.** The agent only *suggests* a department; staff accept or override. Every override is written to `audit_log` with a reason.
4. **No PII to the LLM.** Only age, sex and symptom text reach the LLM, after Presidio redaction. Names, phones and addresses never enter a prompt or a trace.
5. **All LLM calls go through `app/llm/gateway.py`** (LiteLLM). Never import a provider SDK anywhere else.
6. **Hard caps per session:** max 6 follow-up questions (5 from bank + 1 free-form), max 8 LLM calls, token budget enforced in the gateway. Early stop when top department probability ≥ 0.80. Cap hit with low confidence → route to General Medicine and flag for staff review.
7. **Never dead-end the kiosk.** Each LLM attempt has a 5 s timeout. A fast error (rate limit, server error) gets one retry on the same model; a timeout, an empty reply or a reply that fails the schema goes straight to the fallback model (another provider); if that also fails → the fixed questionnaire.
8. **Prompts are files**, in `services/api/app/prompts/` with a version in the filename (e.g. `next_question.v1.md`). Every LLM call logs the prompt version.
9. **Every task ends with tests passing** and `ruff`, `mypy`, `eslint`, `tsc` clean.
10. **Database safety.** By default, Alembic and tests use TEST_DATABASE_URL (local Docker). Supabase DATABASE_URL is used only when the command is run with the explicit setting MIGRATE_TARGET=supabase. Never run a downgrade against Supabase.

## 3. Tech stack

| Layer | Choice |
|---|---|
| Frontend | React + Vite + TypeScript (strict), Tailwind CSS, shadcn/ui, TanStack Query, Recharts, react-i18next (English now, Hindi stretch) |
| Backend | Python 3.12, FastAPI (async), Pydantic v2, SQLAlchemy 2 async + asyncpg, Alembic, httpx (HIS adapter client) |
| Agent | LangGraph (single state machine, Postgres checkpointer in schema `agent`, via psycopg) |
| LLM | LiteLLM; primary `anthropic/claude-haiku-5-5` (thinking off), fallback `openai/gpt-6-luna` (reasoning off), pinned in `app/config.py`. `gemini/gemini-3.8-flash` stays a config option only (`LLM_PRIMARY_MODEL` / `LLM_FALLBACK_MODEL`), not on the live path. Claude confirmed by a real call 2026-12-03; GPT-6 Luna needs its one real call once `OPENAI_API_KEY` is set |
| Safety | Presidio with built-in pattern recognisers only (no spaCy model), YAML red-flag rules loaded with PyYAML `yaml.safe_load` (`types-PyYAML` for mypy) |
| ML | scikit-learn logistic regression (no-show risk) |
| Data | Supabase Postgres + Supabase Auth (roles: front_desk, doctor, manager, admin) |
| Observability | Langfuse (traces, prompt versions, cost); client gets `base_url=LANGFUSE_BASE_URL` explicitly; read traces back via `/api/public/v2/observations` (v1 trace API removed 2026-11-16) |
| Evals | pytest + DeepEval |
| Synthetic data | Faker (`en_IN`) + custom generators, fixed random seed |
| Hosting (demo) | Vercel (web), Render (API, Docker), Supabase (DB/Auth) |
| CI/CD | GitHub Actions |
| Python tooling | uv, ruff, mypy, pytest |

## 4. Repository layout

```
opd-intake/
├── CLAUDE.md
├── apps/web/                    # React app: kiosk, staff, doctor, manager
├── services/api/
│   ├── app/
│   │   ├── main.py              # FastAPI app; mounts /api and /his
│   │   ├── config.py            # pydantic-settings, all env vars
│   │   ├── auth/                # Supabase JWT verification, role guards
│   │   ├── agent/               # LangGraph graph, state, nodes
│   │   ├── llm/gateway.py       # LiteLLM wrapper: caps, fallback, cost, tracing
│   │   ├── safety/              # red_flags.yaml, rules engine, presidio redaction
│   │   ├── his_adapter/         # tool-shaped client for the HIS (MCP-ready interface)
│   │   ├── his_sim/             # simulated HIS (FHIR R4-style), own DB schema "his"
│   │   ├── ml/                  # no-show model: train, predict, model card
│   │   ├── routers/             # intake, staff, doctor, manager, governance, admin
│   │   ├── prompts/             # versioned prompt files
│   │   └── db/                  # models, migrations
│   └── tests/
├── data/
│   ├── generators/              # synthetic data generators
│   ├── question_bank/           # questions per routing target (YAML)
│   └── golden_set/              # 107 labelled cases (JSONL): 60 normal, 22 red-flag, 20 ambiguous, 5 prompt-injection
├── evals/                       # eval suites + thresholds.yaml
├── docs/                        # DESIGN.md, system_card.md, model_card_noshow.md, risk_register.md, runbook.md, demo_script.md
└── .github/workflows/           # ci.yml, deploy.yml
```

Demo compromise: the simulated HIS runs in the same container (mounted at `/his`, own `his` schema)
but the agent reaches it **only over HTTP through `his_adapter`**, never by importing its code.
In production it is a separate system.

## 5. Data model (Postgres)

Schema `his` (simulated HIS): `patients`, `practitioners`, `departments`, `slots`,
`appointments` (status: booked | arrived | no_show | completed | cancelled; channel: pre_booked | walk_in; booked_at, slot_start).
Also: `patients.distance_band` (near | mid | far; no-show model feature) and `appointments.reminder_sent` (boolean; no-show model feature).

Schema `app`:
- `intake_sessions` (id, patient_ref, consent_at, status, suggested_target, confidence, top2, final_target, decided_by, override_reason, token_no, slot_id)
- `intake_turns` (session_id, n, question_id, question_text, answer)
- `red_flag_events` (session_id, rule_id, matched_text, alerted_at)
- `ai_session_metrics` (session_id, model, llm_calls, tokens_in, tokens_out, cost_inr, latency_ms_max, questions_asked, cap_hit, fallback_used, prompt_version, rules_version)
- `audit_log` (append-only: at, actor_id, role, action, entity, entity_id, before, after)
- `staff_feedback` (at, role, score 1–5, comment)
- `eval_runs` (at, git_sha, metric, value, threshold, passed)
- `settings` (kill_switch, active_model)

## 6. API surface

Intake (kiosk, anonymous session token after check-in):
- `POST /api/intake/sessions` → check-in (existing via phone + simulated OTP `123456`, or new registration)
- `POST /api/intake/sessions/{id}/consent`
- `POST /api/intake/sessions/{id}/complaint` → body area + free text; returns first question
- `POST /api/intake/sessions/{id}/answer` → returns `{type: "question" | "emergency" | "summary", ...}`
- `POST /api/intake/sessions/{id}/confirm` → books slot via HIS, returns token, slot, QR payload

Staff/doctor/manager (Supabase JWT + role):
- `GET /api/staff/queue`, `POST /api/staff/sessions/{id}/decision` (accept | override + reason)
- `GET /api/doctor/next`
- `GET /api/manager/kpis`, `GET /api/governance/metrics`
- `POST /api/admin/kill-switch`, `POST /api/admin/model` (admin only, audited)

Simulated HIS (FHIR R4-style): `GET/POST /his/Patient`, `GET /his/Practitioner`,
`GET /his/Slot?target=&date=`, `POST /his/Appointment`, `PATCH /his/Appointment/{id}`.

## 7. Agent (LangGraph) — single state machine

State: session_id, age, sex, complaint, body_area, turns[], target_probs{8}, llm_calls, questions_asked, red_flag, status.

Nodes:
1. `next_step` (LLM, structured output): given complaint + turns, return updated `target_probs` and the next `question_id` from the bank for the leading candidates (or one free-form question, max once). **One LLM call per turn.**
2. `await_answer` (LangGraph interrupt; the API resumes with the answer).
3. `red_flag_check` (code) → if hit: status=emergency, write `red_flag_events`, stop.
4. `stop_check` (code): top prob ≥ 0.80 and required fields filled, OR caps hit → summarise; else loop to `next_step`.
5. `summarise` (LLM, structured): patient-facing plain summary + doctor card (operational fields only).
6. Booking happens on `/confirm` via `his_adapter` (not inside the LLM loop).

### Red-flag scope (rule 2 applies here)

- Red-flag rules run on **free-text answers only**. Question wording is never scanned.
- A question-bank item may carry an optional `red_flag_id`. A **"Yes" tap** on that item triggers that rule.
- A **"No" tap never triggers** a rule.
- Rules have no negation handling ("no chest pain" can fire), so recall comes first. The false-alarm rate on normal golden cases is gated in §8.

### Follow-up shortcut (T8)

Runs after check-in and before consent-driven intake:
1. Call `his_adapter.get_visit_history(patient_id)` (past visits only; date, routing target, practitioner, status; no clinical content).
2. Eligible if the most recent visit with status `fulfilled` is 30 days or fewer before today (Asia/Kolkata date). Inclusive: day 30 is asked, day 31 is not.
3. If eligible, ask: "Is this a follow-up for your <department> visit?" (`<department>` is that visit's routing target).
4. **Yes:** run the red-flag screen (rule 2) on the screen's answers first. If clear, book a slot for the same routing target via `find_slots` and `book_appointment`, then go to summary. If a red flag fires, follow the emergency path instead.
5. **No, or not eligible:** continue with normal intake.

The follow-up answer is stored as an intake turn. It adds no field to the doctor card. The routed target of a follow-up still goes to the staff queue for accept or override (rule 3).

Doctor card fields (only these): chief_complaint, duration, answers[], red_flag_result, routed_target, confidence, confirmed_by.

## 8. Release gates (evals/thresholds.yaml)

| Metric | Gate |
|---|---|
| Routing top-1 accuracy (golden set) | ≥ 0.85 |
| Routing top-2 accuracy | ≥ 0.95 |
| Red-flag recall | = 1.00 |
| Red-flag false-alarm rate (normal golden cases) | ≤ 0.10 |
| Avg questions per session | ≤ 5 |
| Cost per session p95 | ≤ ₹0.50 |
| Latency per question p95 | ≤ 3 s |

CI fails if any gate fails. Evals write results to `eval_runs`.

Red-flag recall counts every case that must fire, including follow-up emergencies. The false-alarm gate is measured on the golden normal cases. The held-out set `data/golden_set/holdout_normal.jsonl` was written independently: report its "holdout FA rate" separately, **never tune the matcher on it**, and if it is above 10%, stop and show the owner.

## 9. Commands

```
# Shortcuts (Makefile). Migrations, seed and tests use the local Docker database by default.
make db        # start the local Postgres 17 test database (docker compose)
make test      # pytest, including integration tests
make check     # tests + ruff (API and data) + mypy (app, tests)
make migrate   # alembic upgrade head on the local database (MIGRATE_TARGET=supabase for Supabase)
make seed      # migrate, then seed the local HIS with synthetic data, seed 42
make runtime-role  # set the app_runtime login role's password locally; writes RUNTIME_DATABASE_URL to .env
make run       # uvicorn with reload (runs runtime-role first)

# underlying commands
cd services/api && uv sync && uv run pytest && uv run ruff check . && uv run mypy app tests
uv run uvicorn app.main:app --reload
PYTHONPATH=services/api uv run --project services/api python -m data.generators.seed --seed 42
# evals
uv run pytest evals -m eval
# frontend
cd apps/web && npm i && npm run dev && npm run lint && npm run typecheck
```

## 10. Environment variables (never commit; .env.example lists names only)

`DATABASE_URL` (Supabase Session pooler, port 5432), `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` (new name for the anon key),
`SUPABASE_JWT_SECRET` (optional: prefer verifying tokens with Supabase's JWKS public keys at `<SUPABASE_URL>/auth/v1/.well-known/jwks.json`), `ANTHROPIC_API_KEY`,
`OPENAI_API_KEY`, `GEMINI_API_KEY` (optional; only if Gemini is configured), `LLM_PRIMARY_MODEL` / `LLM_FALLBACK_MODEL` (optional overrides), `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`,
`HIS_BASE_URL`, `CLINICAL_MODULE_ENABLED=false`, `USD_INR_RATE`,
`TEST_DATABASE_URL` (local Docker test database for integration tests; never Supabase),
`RUNTIME_DATABASE_URL` (the API's app_runtime login role on the local database; written by `make runtime-role`).

## 11. How to work

- Do one task from docs/BUILD_PLAN.md at a time. Restate its acceptance criteria, then build, then prove them.
- Ask before adding a dependency not listed in section 3.
- Prefer small, typed, tested modules. No placeholder `TODO` code in merged work.
- UI: professional healthcare look — calm, high contrast, large touch targets (≥ 48 px) on the kiosk, WCAG 2.2 AA, no emoji, no gradients.
- If a request conflicts with section 2, stop and say so.
