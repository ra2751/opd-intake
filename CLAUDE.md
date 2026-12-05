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
6. **Hard caps per session:** max 6 questions (the danger-sign checklist counts as 1; the rest from the bank, with at most 1 free-form), max 8 LLM calls, token budget 16,000 per session enforced in the gateway. Early stop when top department probability ≥ 0.70. Cap hit with low confidence → route to General Medicine and flag for staff review.
7. **Never dead-end the kiosk.** Each LLM attempt has a 5 s timeout. A fast error (rate limit, server error) gets one retry on the same model; a timeout, an empty reply or a reply that fails the schema goes straight to the fallback model (another provider); if that also fails → the fixed questionnaire.
8. **Prompts are files**, in `services/api/app/prompts/` with a version in the filename (e.g. `next_question.v1.md`). Every LLM call logs the prompt version.
9. **Every task ends with tests passing** and `ruff`, `mypy`, `eslint`, `tsc` clean.
10. **Database safety.** By default, Alembic and tests use TEST_DATABASE_URL (local Docker). Supabase DATABASE_URL is used only when the command is run with the explicit setting MIGRATE_TARGET=supabase. Never run a downgrade against Supabase.

## 3. Tech stack

| Layer | Choice |
|---|---|
| Frontend | React + Vite + TypeScript (strict), Tailwind CSS, shadcn/ui, TanStack Query, Recharts, react-i18next (English now, Hindi stretch) |
| Frontend (T11, approved) | qrcode (booking QR), lucide-react (icons), Vitest + Testing Library (unit), Playwright + @axe-core/playwright (screens, accessibility, walkthroughs) |
| Backend | Python 3.12, FastAPI (async), Pydantic v2, SQLAlchemy 2 async + asyncpg, Alembic, httpx (HIS adapter client) |
| Backend (T12, approved) | PyJWT[crypto] (verify Supabase ES256 access tokens against the project's JWKS) |
| Agent | LangGraph (single state machine, Postgres checkpointer in schema `agent`, via psycopg) |
| LLM | LiteLLM; primary `anthropic/claude-haiku-5-5` (thinking off), fallback `openai/gpt-6-luna` (reasoning off), pinned in `app/config.py`. `gemini/gemini-3.8-flash` stays a config option only (`LLM_PRIMARY_MODEL` / `LLM_FALLBACK_MODEL`), not on the live path. Claude confirmed by a real call 2026-12-03; GPT-6 Luna needs its one real call once `OPENAI_API_KEY` is set |
| Safety | Presidio with built-in pattern recognisers only (no spaCy model), YAML red-flag rules loaded with PyYAML `yaml.safe_load` (`types-PyYAML` for mypy) |
| ML | scikit-learn logistic regression (no-show risk) |
| Data | Supabase Postgres + Supabase Auth (roles: front_desk, doctor, manager, admin) |
| Observability | Langfuse (traces, prompt versions, cost); client gets `base_url=LANGFUSE_BASE_URL` explicitly; read traces back via `/api/public/v2/observations` (v1 trace API removed 2026-11-16) |
| Evals | pytest; own suite in `app/evals/` (judge = a different model from the one tested, called through the gateway; DeepEval not used because its judge calls would bypass the gateway, rule 5) |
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
├── docs/                        # DESIGN.md, system_card.md, governance_controls.md, risk_register.md, runbook.md, dpdp_consent_text.md, synthetic_data_sheet.md, model_card_noshow.md, waivers.md, demo_script.md
└── .github/workflows/           # ci.yml, deploy.yml
```

Demo compromise: the simulated HIS runs in the same container (mounted at `/his`, own `his` schema)
but the agent reaches it **only over HTTP through `his_adapter`**, never by importing its code.
In production it is a separate system.

## 5. Data model (Postgres)

Schema `his` (simulated HIS): `patients`, `practitioners`, `departments`, `slots`,
`appointments` (status: booked | arrived | no_show | completed | cancelled; channel: pre_booked | walk_in; booked_at, slot_start).
Also: `patients.distance_band` (near | mid | far; no-show model feature) and `appointments.reminder_sent` (boolean; no-show model feature).
T10: `appointments.arrived_at` (set at check-in), `noshow_risk`, `noshow_model_version`, `noshow_reasons` (top reasons, high-risk flag, method), `noshow_scored_at`. The score is used only to add reminders, never to deny care; no overbooking. `app.noshow_models` keeps every trained model with metrics and gate result; only a model that passed the release gate can be active (else the simple rules `rules-v1`). See `docs/model_card_noshow.md`.

Schema `app`:
- `intake_sessions` (id, patient_ref, consent_at, status, suggested_target, confidence, top2, final_target, decided_by, override_reason, token_no, slot_id, is_test). `is_test` (T10b) marks eval, demo and test sessions (`create_app(test_traffic=True)`; the kiosk cannot set it). The learning queue, KPIs and governance panels leave them out; the governance tab shows only a separate "test traffic" count
- `intake_turns` (session_id, n, question_id, question_text, answer)
- `red_flag_events` (session_id, rule_id, matched_text, alerted_at)
- `ai_session_metrics` (session_id, model, llm_calls, tokens_in, tokens_out, cost_inr, latency_ms_max, questions_asked, cap_hit, fallback_used, prompt_version, rules_version)
- `audit_log` (append-only: at, actor_id, role, action, entity, entity_id, before, after)
- `staff_feedback` (at, role, actor_id, score 1–5, comment, simulated)
- `reference_values` (T12, migration 0012: key, value, unit, note, simulated): `opd_fee_inr` = 10, `consult_minutes_baseline` = 12 (simulated, a demo assumption). `intake_sessions.simulated` and `staff_feedback.simulated` mark seeded demo rows; the console shows a "Simulated" badge on any number built from them
- `noshow_contacts` (T12 step 2c, migration 0013: appointment_id, contacted, changed_at, changed_by, role): the no-show list's "Done" tick
- `eval_runs` (at, git_sha, metric, value, threshold, passed)
- `settings` (kill_switch, active_model)

## 6. API surface

Intake (kiosk, anonymous session token after check-in):
- `POST /api/intake/sessions` → check-in (existing via phone + simulated OTP `123456`, or new registration). Optional `X-Kiosk-Id` header (the kiosk's id, from `?kiosk=` or `VITE_KIOSK_ID`): stored on the session so an alert says where the patient is (names from `KIOSK_LOCATIONS`)
- `POST /api/intake/sessions/{id}/consent`
- `POST /api/intake/sessions/{id}/complaint` → body area + free text; returns first question
- `POST /api/intake/sessions/{id}/answer` → returns `{type: "question" | "emergency" | "summary", ...}`
- `POST /api/intake/sessions/{id}/confirm` → books slot via HIS, returns token, slot, QR payload

Staff sign-in (T12, `app/routers/auth.py`): the API signs in to Supabase Auth for the staff member (password grant) and returns the access token; the browser keeps it in memory only and sends it as `Authorization: Bearer`. Tokens are checked against Supabase's JWKS (`app/auth/tokens.py`, ES256, audience `authenticated`); the role is `app_metadata.role` (front_desk | doctor | manager | admin). Patients never sign in.
- `GET /api/auth/config` (demo_mode, demo roles; no secrets), `POST /api/auth/login`, `POST /api/auth/demo-login` (only when `DEMO_MODE=true`; passwords from .env), `GET /api/auth/me`
- Development headers `X-Actor-Id` / `X-Actor-Role` still work in tests (`create_app(dev_auth=True)`) and with `AUTH_DEV_HEADERS=true` locally; refused for Supabase

Staff/doctor/manager (Supabase JWT + role):
- `GET /api/staff/queue` (front_desk, manager, admin): today's non-test sessions with patient name, age/sex, short complaint, follow-up flag, suggested clinic, confidence, flags and plain-English review notes ("Patient wasn't sure about a danger sign – please check"); active alerts (not resolved, not false alarm) with patient, kiosk location, alerted/acknowledged times, unacknowledged emergencies first; today's no-shows; the 8 targets. The console polls it every 5 s
- `POST /api/staff/red-flag-events/{id}/acknowledge` ("staff on the way": who + when) then `.../resolve` (only after acknowledge; the alert leaves the active list): front_desk, manager, admin; audited (`alert_acknowledge`, `alert_resolve`)
- `POST /api/staff/sessions/{id}/decision` (accept | override + target + reason): audited (`staff_accept` / `staff_override`, reason PII-redacted); an override moves the booking to the first free slot in the new clinic through the HIS adapter (`staff_rebook`) and feeds the learning queue
- `POST /api/staff/appointments/{id}/undo-no-show` (reason): no_show -> arrived, sets `arrived_at`, audited with before/after
- `GET /api/doctor/next` (doctor): the signed-in doctor's own clinic only (`app_metadata.clinic` on the account; none set -> 403). The patient called in, else the next by appointment time; `waiting` counts this clinic's patients not yet called in. Card: name, age, sex, token, appointment time, clinic, AI confidence, "went to staff review (low confidence)", follow-up + last visit, complaint, duration, answers as asked, danger signs ticked, confirmed by
- `POST /api/doctor/sessions/{id}/call-in` then `.../seen` (doctor, own clinic, one patient at a time): audited (`doctor_call_in`, `doctor_seen` with consult minutes); the HIS appointment goes arrived, then completed, through the HIS adapter
- `GET /api/intake/sessions/{id}/follow-up` (kiosk session token): clinic and last doctor for the follow-up confirm step ("Book a follow-up with <clinic> (<doctor>)?")
- Manager console (T12 Part B, `app/manager/`): `GET /api/manager/kpis` (manager, admin: 7 days, IST; average wait check-in -> called in, doctor minutes per consult with kiosk vs the `consult_minutes_baseline` reference value, no-show rate of kiosk bookings past the 30 min grace, correct allocation = latest eval top-1 + live override rate, staff satisfaction; each with a daily trend and a `simulated` flag), `GET /api/governance/metrics` (manager, admin: cost p50/p95/daily spend vs the `opd_fee_inr` reference value, eval history from `evals/reports/*-real-*.md`, override/cap-hit/unsure rates, red-flag alerts today, recall gate, prompt/rules/bank versions, models, kill switch, last changes, active waivers, separate test-traffic count), `GET /api/governance/reports/eval` and `/reports/model-card` (the latest real eval report and `docs/model_card_noshow.md`), `POST /api/staff/feedback` (any staff role: score 1–5 + optional comment, PII-redacted, audited `staff_feedback`). Every number comes from a table or a report file; test sessions are left out everywhere except the test-traffic count. The high-risk list carries `scorer` (rules or model, with "Model failed its release gate – simple rules in use"). Step 2c (`app/manager/insights.py`): each KPI has `status` (improving | stable | attention | null: the mean of the last 3 days with data against the days before, within 10% = stable; null under 5 days of data) and a `detail` count for the "so what" line (waited over 30 min, missed kiosk appointments, moved by staff among the last 20 decisions, ratings of 4 or 5); `alerts` (open now, by the front desk's own rule, and average minutes to acknowledge); `noshow_scorer` (the real scorer state, for the model-card summary). Governance has `verdict` (the latest real eval report: safety gates = `red_flag_recall`, `red_flag_false_alarm`, `summary_faithfulness` from evals/thresholds.yaml; other gates met, waived with the earliest active waiver expiry, failed) and `noshow_scorer`. The learning panel adds `queue_oldest_days` and `queue_simulated`
- `POST /api/manager/noshow/{appointment_id}/contacted` {done} (front_desk, manager, admin): the no-show list's "Done" tick (`app.noshow_contacts`, migration 0013; untick sets contacted false, app_api never deletes); audited `noshow_contacted` with before/after; never changes the appointment or its risk score. The high-risk list carries `contacted` per item and a `contacted` count
- `GET /api/manager/noshow/high-risk?date=` (default tomorrow: high-risk appointments, top-3 reasons, reminder suggestion; front_desk, manager, admin), `POST /api/manager/noshow/score?date=` (T10; manager, admin)
- Learning loop (T10b, `docs/system_card.md`): `POST /api/doctor/sessions/{id}/feedback` (doctor, T12 shape: `thumbs_up`; on a thumbs-down a required `reason_code` = wrong_clinic | summary_wrong | questions_not_useful | should_be_urgent | other, `correct_target` required for wrong_clinic and stored as the doctor's label, optional `note` up to 300 characters, PII-redacted; should_be_urgent enters the queue as high priority), `POST /api/staff/red-flag-events/{id}/false-alarm` (front_desk, doctor, manager), `GET /api/learning/queue` (high priority first), `POST /api/learning/queue/{id}/review` (manager, doctor, admin: correct clinic + note, pending -> reviewed), `GET /api/manager/learning` (manager, admin: override rate by week, top override reasons, queue size by reason, doctor thumbs-down by reason). All writes audited. The AI never changes itself: reviewed cases become golden cases only after a named approval (`python -m app.learning.export`, then `... approve`), and every change passes the eval gate before release
- `GET /api/admin/settings`, `POST /api/admin/kill-switch` {on, reason}, `POST /api/admin/model` {model, reason} (admin only; audited `kill_switch` / `model_switch` with before/after and reason; 409 if nothing changes). The model switch only reorders the two pinned models (`Gateway.plan(first)`; the graph passes `app.settings.active_model`)
- Staff navigation (T12 Part B, `apps/web/src/staff/guard.ts`): manager = Dashboard, AI Governance, No-show list, Learning, Front desk; admin = the same + Settings; front desk = Front desk, No-show list (they make the reminder calls and tick "Done"); doctor = Doctor. Manager and admin land on the Dashboard, the front desk on the Front desk

Simulated HIS (FHIR R4-style): `GET/POST /his/Patient`, `GET /his/Practitioner`,
`GET /his/Slot?target=&date=`, `POST /his/Appointment`, `PATCH /his/Appointment/{id}`.

## 7. Agent (LangGraph) — single state machine

State: session_id, age, sex, complaint, body_area, turns[], target_probs{8}, llm_calls, questions_asked, red_flag, status.

Nodes:
1. `next_step` (LLM, structured output): given complaint + turns, return updated `target_probs` and the next `question_id` from the bank for the leading candidates (or one free-form question, max once). **One LLM call per turn.** Bank v4 (T9, from the specialist draft; NOT clinically validated) groups questions by complaint (back pain, headache, fits... 15 groups). Code picks the complaint's groups from its words first; the body-area tap adds groups only when the words match none. It offers their questions in phase order (1 easy opening, 2 describe, 3 deciding), only "needs" questions whose words the patient used (every question worded around a symptom, such as "the shaking" or "the attack", needs the patient to have mentioned it), and (bank v5, T12) only body-part questions (`body_part` regex: shoulder, back, neck, hand and wrist, knee, leg joints; bank v6: joint questions need a joint named, and calf, thigh or leg complaints get the leg_pain group) about a body part the patient named; the fixed questionnaire skips them the same way. Every question has a neutral option ("Not sure" or "Doesn't apply to me"), so no answer is forced, and a `status` (draft | approved | retired) and `version`: the agent never uses retired questions (`load_bank` leaves them out). Code never offers a safety question (the checklist always asks those), one the complaint already answers (`app/agent/facts.py`: side, duration, body part, sudden onset, matched to the bank's `fact` field, plus `answered_by` patterns; a negated or hedged mention does not count, so it errs on asking), or a repeat (one "how long" answer covers every "how long" question); it offers only questions for the leading 2-3 clinics, and the free-form question only after two answers. Known facts go to the AI as `facts_known`. Temperature 0 where the model accepts it (Claude Haiku 5.5 allows only its default).
2. `await_answer` (LangGraph interrupt; the API resumes with the answer).
3. `red_flag_check` (code) → if hit: status=emergency, write `red_flag_events`, stop.
4. `stop_check` (code): top prob ≥ 0.70 and required fields filled, OR caps hit → summarise; else loop to `next_step`.
5. `summarise` (no LLM call): the patient-facing summary is built **in code** from the exact questions and answers (as asked; a "No" is never generalised; nothing the patient did not say). The doctor card's `chief_complaint` is **always the patient's own complaint text, word for word** (T12: the AI writes no card text; `next_step.v6` has no chief_complaint field, and a reply that adds one is rejected). Duration comes only from the patient's answer to a "how long" question or their own phrase in the complaint (`duration_phrase`: "since two days", "last year", "2 weeks ago", "since childhood").
6. Booking happens on `/confirm` via `his_adapter` (not inside the LLM loop).

### Red-flag scope (rule 2 applies here)

- **Danger-sign checklist (code, before any LLM call):** right after the complaint, one multi-select screen lists the 11 general danger signs, then the safety questions of every group the complaint words or the body-area tap point to (every group's when none does), plus "None of these". Nothing the complaint says removes a sign. Each tick fires its rule. It counts as 1 of the 6 questions. Safety questions are never offered to the LLM, so recall does not depend on the AI.
- **Rule levels (rules v4):** `emergency` (default) stops the kiosk and alerts staff. `urgent` (RF-HOTJOINT-01 hot joint with fever, RF-CALFCLOT-01 swollen painful calf) writes `red_flag_events` and an `urgent_flag` audit entry, flags the session for staff review with "priority: ..." after any other reason, and the patient carries on to booking (no emergency screen). An urgent bank question with no rule (e.g. weight loss) adds the same priority tag on a Yes.
- **"Not sure" is never "No" (T9):** every checklist offers "I am not sure about one of these"; ticking it, or answering "Not sure" to a danger-sign question, records `UNSURE-DANGER-SIGN` and gives an urgent staff priority tag ("unsure on danger sign: ..."), with no emergency screen. A real sign ticked with it still fires its emergency rule.
- Checklist ticks never go into the chief complaint (they are on the doctor card as the red-flag result), and a "Not sure" answer is never used as the duration.
- Red-flag rules run on **free-text answers only**. Question wording is never scanned.
- A question-bank item may carry an optional `red_flag_id`. Ticking its sign on the checklist triggers that rule.
- An unticked sign (or "None of these") **never triggers** a rule.
- Rules have no negation handling ("no chest pain" can fire), so recall comes first. The false-alarm rate on normal golden cases is gated in §8.

### Follow-up shortcut (T8)

Runs after check-in and before consent-driven intake:
1. Call `his_adapter.get_visit_history(patient_id)` (past visits only; date, routing target, practitioner, status; no clinical content).
2. Eligible if the most recent visit with status `fulfilled` is 30 days or fewer before today (Asia/Kolkata date). Inclusive: day 30 is asked, day 31 is not.
3. If eligible, ask: "Is this a follow-up for your <department> visit?" (`<department>` is that visit's routing target).
4. **Yes:** run the danger-sign checklist (rule 2) first. If clear, book a slot for the same routing target via `find_slots` and `book_appointment`, then go to summary. If a red flag fires, follow the emergency path instead.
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
# evals (T9): scripted (no cost) / real providers (paid, capped at Rs 40); report in evals/reports/
make eval
make eval-real
# no-show model (T10): train (switched in only if it passes the gate), score tomorrow, mark no-shows
make noshow-train
make noshow-score
make mark-no-shows
# learning loop (T10b): export reviewed cases as candidates; approve needs a named person
make learning-export
# frontend (T11): local API with a free scripted AI stand-in on :8000, then the kiosk on :5173
cd services/api && uv run python -m app.devserver      # --real uses the paid providers
#   --local-sign-in: staff demo sign-in with a local stand-in for Supabase Auth (before the demo
#   accounts exist); --test-traffic: mark sessions as test traffic (default: ordinary, so they show
#   in the staff queue); --demo-day: start from a fresh demo morning (below); --port (default 8000)
# demo data (T12): clear local sessions, seed a realistic morning (21 synthetic patients, all 8
# clinics, 1 emergency, 1 urgent, 1 override, 1 no-show, follow-ups), 6 days of history and staff
# ratings for the dashboard trends (all marked simulated), score tomorrow's no-show list, and turn
# the kill switch off with the primary model first (audited as demo-day-seed). LOCAL database only.
make demo-day
# staff demo accounts (T12): create or update the 4 Supabase Auth users from .env (no DB seeding)
cd services/api && uv run python -m app.auth.demo_users
cd apps/web && npm i && npm run dev && npm run lint && npm run typecheck && npm test
cd apps/web && npm run e2e:screens        # every kiosk screen at both sizes and every staff screen
                                          # per role at 1366x768: axe + touch targets (CI)
cd apps/web && npm run e2e:walkthroughs   # staff screens on a fresh demo morning, then kiosk and staff
                                          # paths against the local API (local only; API_PORT=8001
                                          # if :8000 is busy)
```

## 10. Environment variables (never commit; .env.example lists names only)

`DATABASE_URL` (Supabase Session pooler, port 5432), `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` (new name for the anon key),
`SUPABASE_JWT_SECRET` (optional: prefer verifying tokens with Supabase's JWKS public keys at `<SUPABASE_URL>/auth/v1/.well-known/jwks.json`), `ANTHROPIC_API_KEY`,
`OPENAI_API_KEY`, `GEMINI_API_KEY` (optional; only if Gemini is configured), `LLM_PRIMARY_MODEL` / `LLM_FALLBACK_MODEL` (optional overrides), `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`,
`HIS_BASE_URL`, `CLINICAL_MODULE_ENABLED=false`, `USD_INR_RATE`,
`TEST_DATABASE_URL` (local Docker test database for integration tests; never Supabase),
`RUNTIME_DATABASE_URL` (the API's app_runtime login role on the local database; written by `make runtime-role`),
`SUPABASE_SECRET_KEY` (T12: only for `python -m app.auth.demo_users`), `DEMO_MODE` (T12: `true` shows the demo sign-in buttons; unset in production), `DEMO_PASSWORD_FRONT_DESK` / `_DOCTOR` / `_MANAGER` / `_ADMIN` (T12: demo account passwords, never in code), `KIOSK_LOCATIONS` (T12, optional: `kiosk-1=Main entrance, ground floor;kiosk-2=...`; not secret). Frontend: `VITE_KIOSK_ID` (optional, default `kiosk-1`).

## 11. How to work

- Do one task from docs/BUILD_PLAN.md at a time. Restate its acceptance criteria, then build, then prove them.
- Ask before adding a dependency not listed in section 3.
- Prefer small, typed, tested modules. No placeholder `TODO` code in merged work.
- UI: professional healthcare look — calm, high contrast, large touch targets (≥ 48 px) on the kiosk, WCAG 2.2 AA, no emoji, no gradients.
- If a request conflicts with section 2, stop and say so.
