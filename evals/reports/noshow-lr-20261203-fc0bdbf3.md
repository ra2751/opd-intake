# No-show model training report: noshow-lr-20261203-fc0bdbf3

- Trained: 2026-12-04 12:08 IST. History before 2026-12-03.
- Time-based split: train = visits before 2026-10-22 (6325 rows); test = 2026-10-22 to 2026-12-02 (1955 rows, 232 no-shows).
- Release gate: **FAIL**. Not activated; still using the simple rules (rules-v1).

## Accuracy on the test months

| Measure | Value | Gate |
|---|---|---|
| AUC | 0.646 | >= 0.65 |
| AUC of the simple rules (rules-v1), same months | 0.610 | |
| Brier score | 0.1022 | (lower is better) |
| Brier, always guessing the average (11.1%) | 0.1047 | |
| Brier skill (1 - model / average guess) | 0.024 | >= 0.0 |
| Calibration error (ECE, 10 groups) | 0.0208 | <= 0.05 |
| Test rows / no-shows | 1955 / 232 | >= 500 / 50 |

Checks: enough_test_rows pass, enough_test_no_shows pass, auc FAIL, calibration_ece pass, brier_skill pass

## Reliability (predicted vs actual, 10 equal-size groups)

| Group | Appointments | Predicted | Actual |
|---|---|---|---|
| 1 | 195 | 4.5% | 4.1% |
| 2 | 196 | 5.1% | 5.6% |
| 3 | 195 | 5.9% | 7.2% |
| 4 | 196 | 7.1% | 9.2% |
| 5 | 195 | 8.9% | 11.3% |
| 6 | 196 | 11.8% | 14.3% |
| 7 | 195 | 13.3% | 10.8% |
| 8 | 196 | 15.5% | 17.3% |
| 9 | 195 | 18.5% | 14.4% |
| 10 | 196 | 27.7% | 24.5% |

## Weights (what raises or lowers the risk)

| Feature | Weight | Training average |
|---|---|---|
| lead_days | +0.029 | 4.368 |
| prior_no_shows | +0.599 | 0.070 |
| no_reminder | +1.145 | 0.437 |
| walk_in | -0.047 | 0.199 |
| monday | +0.118 | 0.154 |
| saturday | +0.306 | 0.162 |
| distance_mid | +0.138 | 0.397 |
| distance_far | +0.476 | 0.248 |
| intercept | -3.128 | |

## Fairness by age band: model (test months)

| Group | n | Actual | Predicted (average) | AUC | Flagged high risk (>= 20%) |
|---|---|---|---|---|---|
| 1-17 | 248 | 12.5% | 11.8% | 0.651 | 11.3% |
| 18-39 | 585 | 13.2% | 12.4% | 0.637 | 14.4% |
| 40-59 | 605 | 11.1% | 11.7% | 0.653 | 10.4% |
| 60+ | 517 | 11.0% | 11.4% | 0.648 | 8.5% |

## Fairness by distance band: model (test months)

| Group | n | Actual | Predicted (average) | AUC | Flagged high risk (>= 20%) |
|---|---|---|---|---|---|
| far | 502 | 17.1% | 15.5% | 0.614 | 23.9% |
| mid | 754 | 9.7% | 11.3% | 0.638 | 9.2% |
| near | 699 | 10.4% | 9.8% | 0.649 | 4.3% |

## Fairness by age band: simple rules (rules-v1) (test months)

| Group | n | Actual | Rules score (average) | AUC | Flagged high risk (>= 50%) |
|---|---|---|---|---|---|
| 1-17 | 248 | 12.5% | 18.3% | 0.614 | 16.9% |
| 18-39 | 585 | 13.2% | 17.8% | 0.611 | 16.2% |
| 40-59 | 605 | 11.1% | 16.7% | 0.620 | 12.6% |
| 60+ | 517 | 11.0% | 17.4% | 0.594 | 13.7% |

## Fairness by distance band: simple rules (rules-v1) (test months)

| Group | n | Actual | Rules score (average) | AUC | Flagged high risk (>= 50%) |
|---|---|---|---|---|---|
| far | 502 | 17.1% | 37.6% | 0.601 | 42.0% |
| mid | 754 | 9.7% | 10.5% | 0.594 | 5.3% |
| near | 699 | 10.4% | 10.3% | 0.551 | 4.7% |
