# System card: OPD Intake & Routing

What this system is for, who uses it, what data it handles, how it decides, how well it does and
where it falls short. Every number here comes from this repository; where something is not built,
it says so. Related documents: [governance controls](governance_controls.md),
[risk register](risk_register.md), [runbook](runbook.md),
[consent notice draft](dpdp_consent_text.md), [synthetic data sheet](synthetic_data_sheet.md),
[no-show model card](model_card_noshow.md), [eval waivers](waivers.md).

**Status:** a demo. All patients, doctors and appointments are synthetic. It is not deployed to
real patients (deployment, T13, is not built).

## 1. Purpose and intended use

The system is a kiosk for the outpatient department (OPD) of a fictitious multi-specialty hospital
in Bengaluru. A patient checks in, types why they came, answers a few short questions, and is
booked into one of 8 clinics: General Medicine, Orthopaedics, Cardiology, and five neurology
clinics (Stroke, Epilepsy, Movement disorders, Headache, Neuromuscular).

It is **administrative only**:

- **Human-confirmed.** The AI only suggests a clinic. Staff accept or override every suggestion.
- **No diagnosis.** No field named or meaning diagnosis, assessment or likely condition exists in
  any schema, prompt or screen. The doctor card holds only the patient's complaint, how long it
  has lasted, their answers, the red-flag result, the clinic, the AI's confidence and who
  confirmed it.
- **No urgency scoring.** The AI gives no urgency score. Red flags are fixed rules in code.
- **No treatment advice.** The kiosk says: "This is not a medical diagnosis."
- **Clinical module: a disabled flag only.** `CLINICAL_MODULE_ENABLED=false` appears in
  `.env.example` and `CLAUDE.md`. No code reads it and there is no clinical module behind it.

Not intended for: handling emergencies (a red flag stops the kiosk and alerts staff), deciding
who gets care, or any clinical decision.

## 2. Users and roles

| User | What they do | Screens |
|---|---|---|
| Patient | Checks in, gives consent, types the complaint, answers questions, confirms the booking | Kiosk (no sign-in) |
| Front desk | Accepts or overrides the suggested clinic, handles red-flag alerts (acknowledge, then resolve), undoes a no-show for a late arrival, ticks reminder calls on the no-show list | Front desk, No-show list |
| Doctor | Sees their own clinic's queue, calls patients in, marks them seen, gives thumbs up or down on the routing | Doctor |
| Manager | Reads KPIs, AI governance, the learning queue and reports; reviews queued cases | Dashboard, AI Governance, Learning, No-show list, Front desk, reports |
| Admin | Everything a manager does, plus the kill switch and model switch | All manager screens plus Settings |

The role comes only from the Supabase sign-in token (`app_metadata.role`). Staff sign in at
`/staff/login`. Approving a reviewed case into the golden set is a separate command that records
the approver's name (section "Controlled learning loop").

## 3. Data

### What is collected

| Step | Data | Where it is kept |
|---|---|---|
| Check-in | Returning patient: mobile number and a code (simulated, fixed at 123456; no SMS is sent). New patient: mobile number, full name, age, sex and locality | Simulated HIS (`his.patients`) |
| Consent | Yes or no. A "no" is counted anonymously (id and time only) | `app.consent_declines` |
| Intake | Body area, complaint text, answers to each question, the AI's suggestion and confidence, red-flag events | `app.intake_sessions`, intake turns, `app.red_flag_events` |
| Booking | Clinic, slot, token number | Simulated HIS (`his.appointments`) |
| Staff use | Accept or override with a reason, alert actions, feedback, settings changes | `app.audit_log` (append-only) and the matching tables |
| AI calls | Cost, tokens, model, fallback used | `app.ai_session_metrics`; the redacted text and reply also go to Langfuse traces |

Check-in comes before the consent screen. A new patient's registration is therefore stored in the
simulated HIS even if they then decline consent.

### What is sent to the AI provider

Only: age, sex, the body area tapped, the complaint text and the answers so far (with the question
text). Before it leaves, `services/api/app/llm/redaction.py` replaces Indian mobile numbers,
emails, 12-digit ID numbers, and the patient's own name, phone and locality with placeholders
such as `[NAME]` and `[PHONE]`. The same redacted text is what Langfuse stores.

### What is never sent

The patient's name, mobile number, locality, HIS record, visit history, appointment details and
staff names. These are not passed to the AI call at all; redaction is the second line of defence.
Limit: a name the system was not told about (a relative's name typed into the complaint) can get
through. The kiosk asks "Please don't type names of people" (risk R-01).

### Retention

No retention period is decided and no deletion job is built (risk R-15). Browser storage and the
URL never hold patient data. The kiosk clears itself 80 seconds after the last tap (a warning at
60 seconds, a reset 20 seconds later).

## 4. How it decides

1. **Rules first.** 18 red-flag rules (16 emergency, 2 urgent) in
   `services/api/app/safety/red_flags.yaml` run in code on every free-text answer. An emergency
   rule stops the kiosk at once and alerts the front desk. The AI cannot change or skip them.
2. **Danger-sign checklist in code.** The first question of every session is a fixed checklist:
   11 general danger signs plus the safety questions of each complaint group that may apply. A
   "Not sure" on a danger sign raises an urgent staff alert; it is never treated as "No".
3. **AI-chosen questions.** The AI picks questions only from the question bank, up to 6 adaptive
   questions. Every reply is checked against a fixed schema; a failing reply goes to the fallback.
4. **Confidence bar 0.70.** The AI stops early when one clinic reaches 0.70. If none does by the
   end, the patient goes to General Medicine, flagged for staff review.
5. **Caps.** At most 8 AI calls and 16,000 tokens per session; each call times out after 5 s.
   When a cap is hit, or both models fail, or the kill switch is on, the kiosk uses the fixed
   questionnaire (5 questions) instead.
6. **Staff confirm.** Staff accept or override every routing. Overrides need a reason and are
   audited.

Models (from the latest eval report): primary `anthropic/claude-haiku-5-5`, fallback
`openai/gpt-6-luna`. An admin can switch which one is tried first.

## 5. Evaluation summary

The latest eval report in the repository is
`evals/reports/2026-12-04-1511-real-9a4f745b1874.md` (4 Dec 2026, commit `9a4f745`, real
providers, 123 golden cases, 193 sessions, cost ₹12.71). Result: **pass with waiver**, 8 of 12
gates passed and 4 waived. Later CI runs keep their reports as CI artifacts, not in the
repository.

| Gate | Value | Target | Result |
|---|---|---|---|
| Routing top-1 accuracy | 0.810 | ≥ 0.85 | Waived (W-02) |
| Routing top-2 accuracy | 0.917 | ≥ 0.95 | Waived (W-01) |
| Red-flag recall | 1.000 | ≥ 1.00 | Pass (never waivable) |
| Red-flag false alarms (golden normal cases) | 0.000 | ≤ 0.10 | Pass |
| Average questions per session | 3.244 | ≤ 5.00 | Pass |
| Cost per session, p95 | ₹0.126 | ≤ ₹0.50 | Pass |
| Wait per question, p95 | 1,858 ms | ≤ 3,000 ms | Pass |
| Repeated questions | 0 | 0 | Pass |
| Question relevance, judge average (1–5) | 3.564 | ≥ 4.00 | Waived (W-03) |
| Question relevance, lowest score | 1 | ≥ 2 | Waived (W-04) |
| Summaries with only the patient's facts | 1.000 | ≥ 1.00 | Pass (never waivable) |
| Same top-1 over 3 runs | 0.950 | ≥ 0.90 | Pass |

Clear cases (64): top-1 89.1%, top-2 96.9%. Vague cases (20): top-1 55.0%, top-2 75.0%. The
waivers (`docs/waivers.md`) are owned by the project owner and expire on 31 Dec 2026. Red-flag
recall and summary faithfulness can never be waived.

The no-show model failed its release gate (AUC 0.646 against 0.65), so the no-show list uses
simple rules (`rules-v1`). See `docs/model_card_noshow.md`.

## 6. Known limits

- **Not clinically validated.** The question bank and red-flag rules were drafted with AI help
  for the demo and carry a "not clinically validated" label (risks R-03, R-06).
- **Routing accuracy is below target** and runs under waivers. Stroke (62.5% top-1) and movement
  disorders (70.0%) are the weakest clinics (risks R-04, R-05).
- **The eval uses scripted patient answers**, which often say "No" or "Not sure" on the deciding
  questions. Real patients may do better or worse.
- **Unknown names** typed into the complaint can reach the AI provider (risk R-01).
- **Check-in comes before consent**, so a new patient's registration stays after a decline.
- **English only.** Hindi is a disabled button marked "coming soon"; no Hindi text exists or has
  been reviewed (risk R-16).
- **No escalation** for an unacknowledged emergency alert beyond the Front desk screen (risk R-10).
- **Synthetic data only.** Every KPI that includes seeded or assumed data is labelled "Simulated"
  (`docs/synthetic_data_sheet.md`).
- **Not deployed.** CI and evals run on GitHub; there is no production environment yet.

## 7. Regulation note

**Not legal advice. Needs legal review.** The repository holds no legal analysis. The points below
come from public sources found on 5 Dec 2026 (mostly secondary commentary; the primary documents
were not read) and must be checked by a lawyer before anyone relies on them.

- **CDSCO medical device software.** CDSCO issued its final Guidance Document on Medical Device
  Software on 21 July 2026 (reference CDSCO/MD/GD/MDSW/01/2026, per the commentary). Whether
  software is regulated depends on its **intended use**, not on whether it uses AI; software
  with a medical purpose is classed A to D by risk. This system's intended use is administrative
  (booking and routing, human-confirmed, no diagnosis, no urgency score, no treatment advice).
  Whether that keeps it outside the device definition is a legal question. Turning on a clinical
  module, or adding a diagnosis or urgency output, would very likely change the answer.
  Sources: [Lexology](https://www.lexology.com/library/detail.aspx?g=0049fff8-5f9c-469c-8701-0a30b009a4c5),
  [Pubrica](https://pubrica.com/insights/india-cdsco-medical-device-software-guidance-2026/).
- **DPDP Rules 2025.** Notified in November 2025 (13 or 14 Nov, sources differ) with a phased
  start: some rules at once, the consent manager rule about 12 months later (one source says on
  a date still to be notified), and most obligations on data fiduciaries 18 months later (about
  13 May 2027). The consent notice in `docs/dpdp_consent_text.md` is a draft for that review.
  Sources: [PIB](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf),
  [SCC Online](https://www.scconline.com/blog/post/2025/12/26/digital-personal-data-protection-rules-2025-key-highlights/),
  [YourStory](https://yourstory.com/2025/11/digital-personal-data-protection-dpdp-rules-2025-rollout-over-18-months).

## Controlled learning loop

**The AI never changes itself.** Nothing the system sees in use changes a prompt, the question
bank, a red-flag rule or a model on its own. Signals from real use only put sessions in front of
people. People decide what the right answer was. A different, named person decides whether that
becomes a test case. Every change must pass the same exam (the eval gate) before it can reach
patients.

```mermaid
flowchart LR
    A[Kiosk session] --> B{Signal?}
    B -- staff override --> Q
    B -- doctor thumbs-down --> Q
    B -- confidence below 0.70 --> Q
    B -- 2+ Not sure answers --> Q
    B -- red-flag false alarm --> Q
    B -- unsure on a danger sign --> Q
    Q[(Learning queue<br/>pending)] --> R[Human review<br/>manager or clinician:<br/>correct clinic + note]
    R --> X[Export: candidate<br/>golden cases]
    X --> P{Named person<br/>approves?}
    P -- no --> D[Stays a candidate]
    P -- yes --> G[Golden set<br/>learned.jsonl]
    G --> C[Change proposed:<br/>prompt, bank, rule]
    C --> E{Eval gate<br/>CI + evals}
    E -- fail --> F[Not released]
    E -- pass --> L[Release to patients]
    N[No-show retrain] --> NG{Model release gate<br/>AUC, calibration}
    NG -- fail --> NR[Keep current model<br/>or simple rules]
    NG -- pass --> NA[Switch model, audited]
```

The same loop in plain text:

```
 kiosk session --signal--> LEARNING QUEUE --person reviews--> correct clinic + note
                                                                   |
                                         export (candidate, not in the golden set yet)
                                                                   |
                                    named person approves --> golden set --> EVAL GATE --> patients
                                                                                   |
                                                                       fail: not released
 no-show retrain --> MODEL RELEASE GATE --pass--> switch (audited) | fail --> keep current / rules
```

### 1. Capture

| Signal | Where it comes from | Endpoint or source |
|---|---|---|
| Doctor "Right clinic?" up or down, optional reason (300 characters) | Doctor card | `POST /api/doctor/sessions/{id}/feedback` (doctor) |
| Red-flag alert was a false alarm, with reason | Staff | `POST /api/staff/red-flag-events/{id}/false-alarm` (front desk, doctor, manager) |
| Staff override of the suggested clinic, with reason | Staff console | `intake_sessions.final_target`, `override_reason`. The accept/override endpoint comes in T12 |

Every write goes to `app.audit_log` in the same transaction (`doctor_feedback`,
`red_flag_false_alarm`, `learning_review`, `learning_export`). The audit log is append-only.
Marking a false alarm never loosens a rule. It only queues the session for review. Red-flag recall
stays a gate that can never be waived.

### 2. Learning queue

`app.learning_queue` is a database view, so a session appears as soon as a signal exists. It
needs no background job. Each row lists every reason it entered the queue:

| Code | Reason |
|---|---|
| `staff_override` | Staff changed the suggested clinic |
| `doctor_thumbs_down` | Doctor said the clinic was wrong |
| `low_confidence` | AI confidence below 0.70 |
| `not_sure_answers` | 2 or more "Not sure" answers (a "Did not check" is a normal answer and does not count) |
| `red_flag_false_alarm` | Staff marked a red-flag alert as a false alarm |
| `unsure_danger_sign` | Patient was unsure about a danger sign (`UNSURE-DANGER-SIGN`) |

**Test traffic is left out.** Sessions made by the eval suite, the demo script and the
integration tests carry `intake_sessions.is_test = true`. Code sets it with
`create_app(test_traffic=True)`; the kiosk API has no field for it. Test sessions never enter the
queue or the Learning panel, and T12's KPIs and governance panels leave them out too. The
governance tab shows them only as a separate "test traffic" count. Sessions made before the flag
existed were marked with `python -m app.learning.mark_test --created-before <time> --confirm`
(audited as `mark_test_sessions`).

`GET /api/learning/queue?status=pending&reason=` (manager, doctor, admin) returns the reasons,
the AI's suggestion and confidence, the staff decision, the patient summary and the doctor card.

### 3. Human review

`POST /api/learning/queue/{id}/review` with `correct_target` (one of the 8 routing targets) and
an optional note (manager, doctor as clinician, admin). Status goes from pending to reviewed,
once only (409 after that). A session that is not in the queue gives 404. The audit entry records
before (pending) and after (correct clinic, note, reasons, AI suggestion).

### 4. Improve

- **Candidate golden cases:** `uv run python -m app.learning.export` (in `services/api`) writes
  reviewed, not-yet-exported sessions to `data/golden_set/candidates/` (git-ignored). The
  complaint is redacted again. Each case is checked against the question bank and red-flag
  rules, and any problem blocks approval. **Nothing is added to the golden set here.**
- **Approval:** `uv run python -m app.learning.export approve --file <candidates> --candidate
  C-xxxxxxxx --approved-by "<name>"` appends only clean candidates to
  `data/golden_set/learned.jsonl` (ids `L-01`, `L-02`...), with who reviewed and who approved,
  and rebuilds `golden.jsonl`. The held-out set (`holdout_normal.jsonl`) is never touched.
- **No-show model:** `make noshow-train` saves every model with its metrics. It switches to a new
  model only if it passes the model release gate (AUC at least 0.65, calibration error at most
  0.05, Brier no worse than the average guess). Otherwise the current model stays, or the simple
  rules (see `docs/model_card_noshow.md`). Switching and rejecting are audited.

### 5. Exam gate: nothing reaches patients without passing it

| Change | Exam | Where it is enforced |
|---|---|---|
| Code, prompts, question bank, red-flag rules, golden set (including approved learned cases) | CI: ruff, mypy, all tests, golden-set checks | `ci.yml`, every push and pull request |
| Agent, prompts, LLM, safety, golden set, question bank | Eval gates (CLAUDE.md §8). Red-flag recall and summary faithfulness can never be waived | `evals.yml`, real providers |
| No-show model | Model release gate | `app/ml/gate.py` at training time, and the database (`CHECK (NOT active OR passed_gate)`) |
| Release to patients | CI and evals both green | `deploy.yml` (T13) deploys only after both pass |

Honest limits today:
- The eval workflow runs after a push to main, not on the pull request. GitHub branch protection
  is not available on this repository's plan, so merging cannot be blocked yet. The block is at
  deploy: T13's `deploy.yml` must require both workflows. Until T13 nothing is deployed to
  patients at all.
- People can still make mistakes in review and approval. Both are named and audited, and every
  approved case is a test the system must keep passing.

### 6. Manager "Learning" panel data

`GET /api/manager/learning?weeks=8` (manager, admin):
- override rate per week (decided sessions, overridden, rate);
- the 5 most common override reasons;
- pending queue size, in total and for each of the 6 reasons.

Test sessions are left out of all three.

The screens come in T12.
