# Model card: no-show risk

| | |
|---|---|
| Model | Logistic regression (scikit-learn 1.9), 8 inputs |
| Latest trained version | `noshow-lr-20261203-fc0bdbf3` (trained 2026-12-04 on history before 2026-12-03) |
| Release gate | **Failed** (AUC 0.646, gate 0.65). Not active |
| Scorer in use now | `rules-v1`, the simple-rules fallback |
| Training report | [`evals/reports/noshow-lr-20261203-fc0bdbf3.md`](../evals/reports/noshow-lr-20261203-fc0bdbf3.md) |
| Code | `services/api/app/ml/` (features, model, gate, train, score, store) |
| Owner | Project owner |

## 1. Purpose

The score estimates how likely a booked patient is to miss their appointment. It has one use:
**the OPD manager sends extra reminders to high-risk patients.** It is used only to add
reminders, never to deny, delay, move or downgrade care. There is no overbooking. Overbooking is
on the roadmap and would need its own review.

The score never reaches the kiosk, the intake agent, the doctor card or routing. It is not a
clinical score.

## 2. Data

- **Source:** six months of synthetic appointments from the simulated HIS
  (`data/generators/`, seed 42, 2026-06-04 to 2026-12-02). No real patient data.
- **Rows:** 8,280 visits with a known outcome (completed or no-show). Cancelled visits are left
  out. The no-show rate is 11.3%.
- **Time-based split:** visits before 2026-10-22 train the model (6,325 rows). The last 6 weeks,
  2026-10-22 to 2026-12-02, test it (1,955 rows, 232 no-shows). The model never sees the test
  weeks, the same way a real model never sees the future.
- **Inputs:** all known before the visit.

| Input | Meaning |
|---|---|
| `lead_days` | Days between booking and visit (capped at 60) |
| `prior_no_shows` | The patient's earlier missed visits (capped at 3; only visits before this one) |
| `no_reminder` | No reminder sent yet |
| `walk_in` | Same-day walk-in |
| `monday`, `saturday` | Day of the visit |
| `distance_mid`, `distance_far` | How far the patient lives from the hospital (band) |

**Not inputs:** age, sex, name, locality and anything clinical. Age band is used only to check
fairness.

**Known data limit:** the synthetic generator itself decides no-shows from almost exactly these
inputs plus random noise. That makes the task look easier than real life (real reasons such as
illness, transport and work are not in the data). The noise also caps how well any model can do.

## 3. Accuracy (test weeks)

| Measure | Model | Simple rules |
|---|---|---|
| AUC (0.5 = chance, 1 = perfect ranking) | **0.646** | 0.610 |
| Brier score (lower is better) | 0.1022 (always guessing 11.1%: 0.1047) | not a probability |
| Brier skill vs the average guess | +0.024 | |
| Calibration error, ECE (10 groups) | 0.021 | |

![Reliability plot](figures/noshow_reliability.svg)

In plain words: when the model says 25%, about 24% of those patients really missed. It is well
calibrated. But it separates likely no-shows from others only a little better than chance, because
most no-shows in the data are random noise.

## 4. Release gate (what a model must pass to be used)

Fixed before the first model was trained (`services/api/app/ml/gate.py`):

| Check | Threshold | This model |
|---|---|---|
| AUC | at least 0.65 | 0.646: **fail** |
| Calibration error (ECE) | at most 0.05 | 0.021: pass |
| Brier skill vs average guess | at least 0.0 | +0.024: pass |
| Test rows / no-shows | at least 500 / 50 | 1,955 / 232: pass |

- A model is saved with its metrics and gate result in `app.noshow_models` either way. It
  becomes active only if it passes. The database also refuses an active model that did not pass
  (`CHECK (NOT active OR passed_gate)`), and at most one model is active.
- If no model passes, the system uses `rules-v1`. A point is scored for each of these four
  signs: missed before, booked 14 or more days ahead, no reminder yet (not walk-in), lives far.
  2 or more points (score 0.5 or more) counts as high risk. The rules score is a count, not a
  probability.
- Switching, rejecting, training and scoring all write `app.audit_log`.
- **Decision on record:** this model missed AUC by 0.004. The gate was not lowered to let it
  through. The rules stay in use until a retrained model passes.

## 5. Reasons shown to the manager

For each appointment the top 3 reasons are the inputs that push its risk up the most compared
with an average appointment (weight x (value - average)). Only inputs that are present are shown,
in plain words, for example "missed twice before", "booked 14 days ahead", "no reminder sent yet",
"lives far from the hospital". The rules give the signs that scored a point.

## 6. Fairness (test weeks)

| Group | n | Actual no-show | Model: average prediction | Model: flagged high risk (20% or more) | Rules: flagged high risk |
|---|---|---|---|---|---|
| Age 1-17 | 248 | 12.5% | 11.8% | 11.3% | 16.9% |
| Age 18-39 | 585 | 13.2% | 12.4% | 14.4% | 16.2% |
| Age 40-59 | 605 | 11.1% | 11.7% | 10.4% | 12.6% |
| Age 60+ | 517 | 11.0% | 11.4% | 8.5% | 13.7% |
| Near | 699 | 10.4% | 9.8% | 4.3% | 4.7% |
| Mid | 754 | 9.7% | 11.3% | 9.2% | 5.3% |
| Far | 502 | 17.1% | 15.5% | 23.9% | **42.0%** |

- **Age:** predictions match actual rates within 1 percentage point in every band. Model AUC is
  0.64-0.65 in every band. Age is not an input.
- **Distance:** patients who live far miss more often (17.1%), and both scorers flag them more.
  The rules flag 42% of far patients, because distance is one of only 4 signs. Because the only
  action is an extra reminder, far patients get more help, not less. The cost is reminder fatigue,
  so the manager should watch whether far patients start ignoring reminders.
- Model AUC is lowest for far patients (0.61). Ranking among them is weaker.

## 7. Limits

- Synthetic data only. Real-world accuracy is unknown, and the model must be retrained and
  re-gated on real data before any real use.
- 6 months of history and 1,955 test rows. AUC is uncertain by about plus or minus 0.02, so the
  0.646 result and the 0.65 gate are within noise of each other.
- Inputs describe the booking, not the person's situation. A high score is a prompt to remind,
  not a judgement about the patient.
- Patients with no history look average. New patients cannot have "missed before".
- Reminder status changes after scoring. Re-score after reminders are sent.

## 8. How it runs

| Step | Command or endpoint |
|---|---|
| Retrain (saved; switched in only if it passes the gate) | `make noshow-train` (`python -m app.ml.train --as-of <date>`) |
| Score a day's booked appointments (default tomorrow) | `make noshow-score`, or `POST /api/manager/noshow/score?date=` (manager, admin) |
| High-risk list with top-3 reasons and a reminder suggestion | `GET /api/manager/noshow/high-risk?date=` (manager, admin) |
| Mark missed appointments (every 10 minutes) | `make mark-no-shows` (`python -m app.jobs.mark_no_shows`) |

Each scored appointment stores `noshow_risk`, `noshow_model_version`, `noshow_reasons` and
`noshow_scored_at` in `his.appointments`.

**No-show marking:** an appointment still `booked` 30 minutes after its slot start
(`NOSHOW_GRACE_MINUTES`, 0-240) becomes `no_show`. Checking in sets `arrived` and `arrived_at`, so
a patient who arrived, even late within the grace period, is never marked. Cancelled visits are
never marked. Every change writes an `auto_no_show` audit entry. A patient who arrives after being
marked cannot be checked in through the HIS yet (no_show is final). T12 adds a staff "undo
no-show" action with a reason, written to the audit log.
