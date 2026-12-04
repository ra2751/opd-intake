# Eval gate waivers

A waiver lets deploy go ahead while one release gate (evals/thresholds.yaml) still fails, for a
limited time, with a named owner and a plan to fix it. The eval run (`app.evals.run`) reads the
YAML block below. Deploy proceeds only if **every** failing gate has an active waiver:

- the waiver has not expired (the expiry date is the last day it counts, India time);
- its `scope` check passes (for `scope: vague`, the same gate must pass on the clear cases alone);
- it is not safety-related.

**Never waivable:** red-flag recall (`red_flag_recall`) and summary faithfulness
(`summary_faithfulness`). The eval run rejects any waiver for them, and any waiver marked
`safety_related: true`.

To add a waiver, add an entry below and get it reviewed like code. Remove it when the gate passes.

## Active waivers

### W-01: routing top-2 accuracy on vague (ambiguous) cases

- **Owner:** the project owner. **Expires:** 31 Dec 2026. **Safety-related:** no.
- **Why:** the 20 deliberately vague golden cases ("I fall often and I am forgetful") have no
  single right clinic from the complaint alone; top-2 on them was 80% in the final T9 run. Every
  one of them is sent to General Medicine and flagged for staff review (confidence below 0.70),
  so no patient is routed on the AI's guess alone.
- **Condition:** top-2 on the clear cases (normal and injection) must still meet the 0.95 gate.
- **Fix plan:** (1) add golden answers for the questions the AI actually asks on vague cases, so
  the scripted patient stops answering "No" by default; (2) add 1-2 bank questions that separate
  stroke from movement disorders (memory, falls with stiffness); (3) re-measure on a fresh run
  and on new vague cases written independently (never tuned on).

### W-02: routing top-1 accuracy

- **Owner:** the project owner. **Expires:** 31 Dec 2026. **Safety-related:** no.
- **Why:** top-1 was 0.821 in the final T9 run (gate 0.85): 0.906 on clear cases, 0.550 on
  vague ones. Only 1 of 84 patients went to a wrong clinic with confidence (A-08, sent to General
  Medicine); every other miss went to General Medicine for staff review. Most misses are
  movement and stroke cases whose scripted answers are "No" or "Not sure" on the deciding
  questions (a test limitation).
- **Fix plan:** (1) clinician review of the question bank using recorded conversations;
  (2) stroke-related trigger words (balance, sudden, one side) reviewed with a neurologist;
  (3) a simulated-patient tester to replace scripted answers; (4) pilot data from staff
  overrides (the learning loop).

### W-03 and W-04: question relevance (judge average and lowest score)

- **Owner:** the project owner. **Expires:** 31 Dec 2026. **Safety-related:** no.
- **Why:** in the final T9 run the judge's average relevance was 3.47 (gate 4.0) and the lowest
  score 1 (gate 2); holdout 2.94. The specialist bank (v4) is AI-drafted and not yet reviewed by
  clinicians, and scripted answers make many questions look off-topic.
- **Fix plan:** the same four steps as W-02.

```yaml
waivers:
  - id: W-01
    gate: routing_top2
    scope: vague
    owner: project owner
    expires: 2026-12-31
    safety_related: false
  - id: W-02
    gate: routing_top1
    scope: all
    owner: project owner
    expires: 2026-12-31
    safety_related: false
  - id: W-03
    gate: relevance_avg
    scope: all
    owner: project owner
    expires: 2026-12-31
    safety_related: false
  - id: W-04
    gate: relevance_min
    scope: all
    owner: project owner
    expires: 2026-12-31
    safety_related: false
```
