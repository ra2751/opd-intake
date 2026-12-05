# BUILD_PLAN.md — OPD Intake & Routing System

Deadline: **Sunday 6 Dec 2026** (meeting Monday 7 Dec). Budget: tonight + 4 days × 3–4 h ≈ 14–18 h.
Put this file in `docs/`. Give Claude Code one task at a time:

> "Read CLAUDE.md and docs/BUILD_PLAN.md. Do task T<n>. Restate the acceptance criteria first, then build, then show me the evidence for each criterion."

Commit after every task (`T<n>: <title>`). If a day runs late, use the cut list at the bottom. Never skip tests or the red-flag rules.

Scope already cut: English only (i18n structure kept), staff console merged into the manager view, governance tab = cost, quality, safety + kill switch, golden set of ~100 cases (107), Presidio pattern recognisers only.

---

## Wed 2 Dec (tonight) — Accounts + scaffold

### T0 Accounts and keys (30 min, you, not Claude Code)
- GitHub repo `opd-intake` (private). Supabase project in the Mumbai region. Vercel and Render accounts linked to GitHub. Langfuse Cloud project. Gemini API key (Google AI Studio). Anthropic key (already have).
- Store keys in a local `.env` only (never commit).
- **Accept:** every variable in CLAUDE.md §10 has a value locally.

### T1 Repo scaffold + CI (45 min)
- Monorepo per CLAUDE.md §4; uv project for `services/api`; Vite React TS app in `apps/web`; `.env.example`; README.
- `ci.yml`: ruff, mypy, pytest, eslint, tsc on every push.
- **Accept:** CI green on GitHub; `uvicorn` serves `GET /health`; `npm run dev` shows the app shell.

---

## Thu 3 Dec — Data, simulated HIS, safety rules

### T2b Local test database with Docker (20 min, before T3)
- `docker-compose.yml` with a Postgres 17 service (same major version as Supabase) for tests only.
- `TEST_DATABASE_URL` in `.env` points at it; integration tests use `TEST_DATABASE_URL`, never the Supabase `DATABASE_URL`. Tests run `alembic upgrade head` on the test database first.
- CI: add the same Postgres image as a GitHub Actions service container, so integration tests run on every push instead of skipping.
- **Accept:** `docker compose up -d` then `uv run pytest` passes with zero skipped integration tests locally; the CI run shows integration tests executed, not skipped; no test touches Supabase.

### T2 Database schema + migrations (40 min)
- Alembic migrations for the `his` and `app` schemas (CLAUDE.md §5) against Supabase.
- **Accept:** `alembic upgrade head` runs clean; the app role cannot UPDATE or DELETE `audit_log`.

### T3 Synthetic data generator + seed (60 min)
- 1 hospital, 8 routing targets, ~25 doctors with weekly rosters, ~5,000 patients (Faker `en_IN`, regional name mix, +91 phones, Bengaluru localities), 6 months of appointments with outcomes, one "today" queue.
- No-show outcome generated from a known formula (lead time, prior no-shows, day of week, distance band, reminder) plus noise, so the model has real signal.
- Public reference figures (OPD volume, consult time, no-show rate) recorded with source links in `data/generators/README.md`.
- **Accept:** `seed --seed 42` is reproducible (same counts and checksums twice); sanity checks pass (no double-booked slots, ages 1–95, plausible sex mix).

### T4 Simulated HIS API + adapter (45 min)
- FHIR R4-style endpoints under `/his` (CLAUDE.md §6), backed by schema `his`.
- `his_adapter/` client with tool-shaped functions: `get_patient`, `create_patient`, `find_slots`, `book_appointment`, `update_appointment` (the future MCP tool list).
- **Accept:** adapter tests book and cancel a slot over HTTP; booking a taken slot returns a clean 409.

### T5 Red-flag rules engine (40 min)
- `red_flags.yaml` (id, description, patterns, version). Rule families: chest pain with arm/jaw spread or breathlessness; sudden one-sided weakness, face droop or speech difficulty; sudden worst-ever headache; ongoing seizure; severe breathing difficulty; loss of consciousness; heavy bleeding. Header: "not clinically validated — demo only".
- **Accept:** every rule has positive and negative tests, including synonyms and common typos; runs in < 10 ms.

---

## Fri 4 Dec — Agent, evals, ML

### T6 Question bank + golden set (45 min)
- ~10 questions per routing target in YAML (id, text, tap options, which targets it separates).
- 102 golden cases in JSONL: 60 normal, 22 red-flag (2 per rule, 11 rules), 20 ambiguous; each with age, sex, complaint, scripted answers, expected target, expected top-2, expected red-flag.
- **Follow-up cases:** 10 of the 60 normal cases are follow-up scenarios, each with a scripted visit history: fulfilled visit 5 days ago (asked, yes → booked); fulfilled 29 days ago (asked); fulfilled 31 days ago (not asked); fulfilled exactly 30 days ago (asked; the rule is inclusive, ≤ 30 days); no visit history (not asked); only a no-show or cancelled visit (not asked); latest visit is a different target (asked for that target); two fulfilled visits, the most recent 10 days ago and an older one 40 days ago (asked for the 10-day visit); follow-up answered "no" (normal intake); follow-up with a red flag in the screen (emergency, no booking).
- **Red-flag scope (CLAUDE.md §7):** question-bank items carry an optional `red_flag_id`; a "Yes" tap triggers that rule, a "No" tap never does; rules scan free text only.
- **Eval metric:** red-flag false-alarm rate on the 60 normal cases, gate ≤ 0.10 (CLAUDE.md §8), reported in the eval run.
- **Held-out normal set:** `data/golden_set/holdout_normal.jsonl` (30 cases, written independently by the owner). Its "holdout FA rate" is reported separately, with the cases that fired and why. Never tune the matcher on it; if it is above 10%, stop and show the owner.
- **Accept:** schema validation passes; class balance printed; false-alarm rate reported against its gate; you review 15 random cases.

### T7 LLM gateway (40 min)
- LiteLLM wrapper: Gemini Flash default, Claude fallback, retry once, 8 s timeout, per-session call cap and token budget, Presidio redaction before send, cost in ₹ (LiteLLM cost × `USD_INR_RATE`), Langfuse trace with prompt version, row in `ai_session_metrics`.
- **Accept:** tests prove name and phone never reach the provider payload; cap exceeded raises a typed error; fallback tested with a mocked failure.

### T8 LangGraph agent + intake API (75 min)
- Graph per CLAUDE.md §7 with Postgres checkpointer; intake endpoints; fixed-questionnaire fallback; kill switch honoured.
- **Accept:** end-to-end test drives 3 scripted patients (normal, red-flag, ambiguous); no LLM call after a red-flag trigger; ≤ 8 LLM calls per session; doctor card has only the allowed fields.
- **Accept (follow-up, CLAUDE.md §7):** tests cover: fulfilled visit 10 days ago → asked, "yes" books the same routing target after the red-flag screen; visit 31 days ago → not asked; no visit → not asked; "no" → normal intake; red flag on the follow-up screen → emergency path, no booking; visit history contains no clinical fields.

### T9 Eval suite + CI gate (45 min)
- Replay all 107 golden cases (including the 5 prompt-injection cases) with scripted answers; gates from CLAUDE.md §8; results to `eval_runs`; Markdown report in `evals/reports/`.
- Report routing accuracy per routing target (top-1 and top-2), not only overall; the golden set is not balanced across targets.
- Report the holdout FA rate separately (see T6), and list the known, accepted false alarms with their reasons (`ACCEPTED_HOLDOUT_FALSE_ALARMS` in `app/questions/golden.py`: H-04 negation, H-11 past event; accepted for v1 because recall comes first and staff clear false alarms). They still count in the rate.
- Report latency p50 and p95 per model (Claude Haiku 5.5 primary, GPT-6 Luna fallback), not only overall. If the primary's p95 > 3 s, stop and show the owner the options before changing anything.
- CI job `evals` runs on main and blocks deploy on failure.
- **Accept:** report shows every CLAUDE.md §8 metric against its gate, plus per-target accuracy and the holdout FA rate; a deliberately broken prompt makes CI fail.

### T10 No-show model (30 min)
- Logistic regression; time-based train/test split; AUC, Brier score, reliability plot; coefficients as plain-language reasons; `docs/model_card_noshow.md`; risk score stored on appointments.
- **Accept:** AUC and Brier reported; top-3 reasons shown for high-risk appointments; model version logged.

---

## Sat 5 Dec — React app

### T11 Frontend foundation + kiosk (120 min)
- Design tokens, Tailwind + shadcn/ui, i18n scaffold (English), layout shells, API client.
- Kiosk: language (English only active) → check-in → consent → body map + complaint → questions (tap options) → emergency screen → summary confirm → token + slot + QR.
- Complaint box helper text: "Please don't type names of people" (risk R-01 in `docs/risk_register.md`: names the system was not told about cannot be redacted).
- **Accept:** full kiosk path works against the local API; touch targets ≥ 48 px; no layout break at 1080×1920 portrait and 1366×768; keyboard and screen-reader basics pass.

### T12 Auth + console + doctor view (120 min)
Status: done (2026-12-04). Part A: Supabase Auth with roles and route guards, demo sign-in, front-desk console, doctor view with structured thumbs-down feedback, kiosk follow-up confirm and "Anything new since your last visit?". Part B Sections 1–3: `make demo-day`; front desk alert acknowledge -> resolve with patient, kiosk location and running timer; doctor own-clinic queue, call in -> seen; bank v5/v6 body-part questions; the chief complaint is always the patient's own words (prompt `next_step.v6`, faithfulness 1.000). Part B Sections 4–6: navigation by role (manager and admin land on the Dashboard; each menu lists only that role's pages), OPD KPI dashboard (5 cards with 7-day trends, simulated values labelled), AI Governance tab (cost, quality, safety, change and accountability, separate test-traffic count), "High-risk tomorrow" no-show list (shows "Model failed its release gate – simple rules in use" when the rules are active), Learning panel with the review screen, links to the latest eval report and the no-show model card, admin Settings (kill switch and model switch, reason required, audited), staff rating widget. Migration 0012 (`app.reference_values`, `simulated` flags). `make demo-day` also seeds 6 days of history and staff ratings, scores tomorrow, and turns the AI back on (audited as the seed). Step 2c (2026-12-05, reports made meaningful; no AI, agent, rules, bank or eval file changed): Governance verdict line from the latest eval report and active waivers ("See full report"); three-line no-show model card summary from the real scorer state; a status word (Improving, Stable, Needs attention, with an icon) and a "so what" line on each KPI card; "Alerts open now" and "Average time to acknowledge" on the dashboard, linking to the Front desk; top 3 override reasons as sentences and "N cases waiting for review, oldest D days" on Learning; "Oldest open alert: N min" on the Front desk; a "Done" tick per patient on the no-show list (migration 0013, audited; front desk, manager, admin).
- Supabase Auth with roles and route guards.
- Combined console: live queue (polling 5 s), accept/override with reason, red-flag alert banner, KPI cards (wait time, doctor minutes per consult baseline vs kiosk, no-show rate, correct allocation, staff feedback widget), AI Governance tab (cost: ₹/session p50/p95, daily spend, AI cost vs ₹10 price; quality: eval history, override rate, cap-hit rate; safety: red-flag triggers, recall gate; kill switch and model switch, audited).
- Doctor view: next-patient card.
- Staff accept/override endpoint: `POST /api/staff/sessions/{id}/decision` (accept | override + reason), audited (CLAUDE.md §2 rule 3); the T10b learning queue reads overrides from it.
- Test traffic (T10b): KPI cards, the AI Governance tab and every other panel leave out sessions with `intake_sessions.is_test = true` (eval suite, demo script, tests). The governance tab shows them only as a separate "test traffic" count.
- Staff "undo no-show" for late arrivals: a patient marked no-show by the T10 job (after the 30 min grace) can be set back to arrived by staff, with a reason; audited (before/after), sets `arrived_at`.
- **Accept:** each role sees only its views; override, undo no-show and kill switch write `audit_log`; every number traces to a table.

---

## Sun 6 Dec — Deploy, governance pack, demo

### T13 Deploy + CD (75 min)
- First build and run the API image locally: `docker build -t opd-api services/api` then `docker run --env-file .env -p 8000:8000 opd-api`, and pass the health check plus one full intake session against it.
- Render (API, same Dockerfile), Vercel (web), Supabase; secrets in platform env vars; `deploy.yml` deploys only after CI + evals pass; CORS locked to the Vercel domain.
- **Accept:** public URLs work end to end; a push with a failing test does not deploy.

### T14 Governance pack (30 min)
- `system_card.md`, `risk_register.md`, `runbook.md` (incident + kill switch), DPDP consent text, data sheet for the synthetic data.
- **Accept:** each control in the design doc's governance table points to an artefact or code path.

Status: done (2026-12-05). Documents only; no code, AI, agent, rules, question bank or eval file changed. [System card](system_card.md) (purpose, users, data, how it decides, eval summary, limits, regulation note; learning-loop section unchanged), [governance controls](governance_controls.md) (one table of 22 controls with file paths, checked by `services/api/tests/test_governance_docs.py`), [risk register](risk_register.md) (R-04 to R-16 added), [runbook](runbook.md) (9 incidents plus the kill switch), [consent notice draft](dpdp_consent_text.md) (draft for legal review), [synthetic data sheet](synthetic_data_sheet.md).

### T15 Demo script + dry run (45 min)
- 10–12 minute path: problem (1 min) → kiosk normal patient (2) → red-flag patient (1) → staff override (1) → doctor card (1) → KPIs (1.5) → governance tab + eval report (2) → roadmap: clinical module, MCP, Hindi/voice, real HIS adapters, GCP (1.5).
- Warm Render and Supabase 10 minutes before; local run as backup; screen recording as last resort.
- **Accept:** two timed dry runs under 12 minutes with no errors.

---

## Cut list (in this order, if behind)

1. No-show model wired into booking → show model card and offline results only.
2. Doctor view → show the doctor card inside the console.
3. Model switch → keep the kill switch only.
4. Eval CI gate on deploy → run evals manually and show the report.

Never cut: red-flag rules + tests, PII redaction, caps, audit log, the eval report.
