# System card: OPD Intake & Routing

T14 completes this card (purpose, users, data, controls). This version documents the controlled
learning loop (T10b).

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
