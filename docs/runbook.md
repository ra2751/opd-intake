# Runbook: incidents

What to do when something goes wrong with the OPD Intake & Routing System. Each incident says how
you notice it, who acts, the exact steps, how to confirm it is fixed and what to record.

Read this first:

- **This is a demo.** It is not deployed (T13 is not built). "Production" steps below are the
  steps for the local and CI setup that exist today.
- **Roles, not names.** No named on-call person or phone number is set. "Admin", "manager",
  "front desk" and "doctor" are the system's roles. "Project owner" is the owner named on the eval
  waivers. Fill in real people before any pilot.
- **Commands** run from the project root unless they start with `cd services/api`.
- **Never print a secret.** Do not `cat .env`, `echo $KEY` or paste a key into a terminal, chat or
  ticket. When a check is needed, report only "set" or "MISSING".
- **Local database by default.** Every command uses the local Docker database unless
  `MIGRATE_TARGET=supabase` is set. Never run a downgrade against Supabase.
- **Every staff action is in the audit log** (`app.audit_log`, append-only). There is no audit-log
  screen; read it with a SQL query on the database.

## Kill switch: how to turn it on and off

Use this whenever the AI must stop at once. The kiosk then asks the fixed questionnaire. Red-flag
rules and the danger-sign checklist keep running, and staff still confirm every routing.

**On the screen (admin):**

1. Sign in at `/staff/login` as an admin. Open **Settings**.
2. Under **Kill switch**, type a reason in **Reason for this change** (3 to 300 characters), for
   example "Odd questions from the AI, kiosk 1, 10:40".
3. Click **Turn kill switch on** and confirm "Turn the kill switch on?".
4. The page says "The kill switch is ON. The kiosk uses the fixed questionnaire." and "Saved and
   written to the audit log."

**To turn it back off:** same page, a new reason (for example "Provider fixed, checked one test
session"), **Turn kill switch off**, confirm "Turn the kill switch off?". The page says "The kill
switch is off. The AI is in use."

**By API (admin token):** `POST /api/admin/kill-switch` with
`{"on": true, "reason": "<why>"}` (or `"on": false`). Asking for the state it is already in returns
409.

**Confirm:** the AI Governance tab shows the kill switch state and "Last changed by" with the
admin's role and email. The next kiosk session asks the fixed questions.

**Record:** the reason is saved in the audit log automatically (action `kill_switch`, before and
after, who). Add the incident to your own incident notes with the times on and off.

**Model switch:** on the same Settings page (audited as `model_switch`), **Model switch** lets an admin choose which of the
two configured models is tried first (`POST /api/admin/model` with `{"model": "...", "reason":
"..."}`). Only the two pinned models in the configuration are allowed. Use it when one provider
misbehaves and the other is fine.

---

## 1. AI provider slow or down

**How you notice**
- Kiosk questions take several seconds, or many sessions end on the fixed questionnaire.
- The provider's own status page reports an outage.
- No live latency or outage alert is built. To check, query the local database:
  `SELECT count(*) FILTER (WHERE fallback_used) AS fallback, max(latency_ms_max) AS slowest_ms
  FROM app.ai_session_metrics m JOIN app.intake_sessions s ON s.id = m.session_id
  WHERE s.created_at > now() - interval '1 hour';`
  The AI Governance tab shows the cap-hit rate and cost, which also move in an outage.

**Who acts:** admin.

**Steps**
1. Do nothing at once if the kiosk is still working: each AI call times out after 5 s, then the
   fallback model (another provider) is tried, then the fixed questionnaire. Patients are not
   blocked.
2. If only one provider is down, use the **model switch** to put the healthy model first.
3. If both are slow or failing, turn the **kill switch on** (reason: "Provider outage").
4. To check both models by hand (one paid call per provider):
   `cd services/api && uv run python -m app.llm.smoke --confirm-real-calls`.
   Run it only with the project owner's approval.

**Confirm fixed:** the provider status page is green; the smoke test (if run) passes for both
models; turn the kill switch off and watch one kiosk session reach the AI questions.

**Record:** start and end time, which provider, the switch changes (already audited) and the
number of sessions that used the fixed questionnaire.

## 2. AI giving wrong or odd output

Examples: questions unrelated to the complaint, the same question twice, odd wording.

**How you notice:** staff or doctors report it; doctor thumbs-down with "questions not useful";
override rate jumps on the AI Governance tab; learning queue grows.

**Who acts:** admin (kill switch); manager (review).

**Steps**
1. Turn the **kill switch on** with a clear reason, for example "Repeated odd questions, kiosk 1".
   The reason field is required and goes into the audit log.
2. Note the session ids from the Front desk queue or the Learning screen.
3. Read the AI's trace for a session without a new AI call:
   `cd services/api && uv run python -m app.llm.trace_lookup <trace_id> --hours 24`.
4. Manager: open **Learning**, review each case and record the correct clinic and a note.
5. Do not edit prompts, the question bank or red-flag rules on the spot. Any fix is a code change
   that must pass CI and the eval gates (see `docs/system_card.md`, "Exam gate").

**Confirm fixed:** the change has passed CI and the eval gates; turn the kill switch off with a
reason ("Fix released in commit <sha>, evals passed"); watch one session.

**Record:** session ids, what was wrong, the commit that fixed it and the eval report name.

## 3. Emergency alert not acknowledged

**How you notice:** the Front desk screen shows the alert at the top with "Oldest open alert: N
min" in red; the Dashboard's "Alerts open now" is above zero. There is no sound or pager: someone
must be watching the Front desk screen. Automatic escalation is **not built** (risk R-10).

**Who acts:** front desk; manager if the front desk is not covered.

**Steps**
1. Go to the patient now. The alert card shows which kiosk they are at.
2. Click **Acknowledge (staff on the way)**. This records who went and when.
3. Take the patient to Emergency, then click **Resolved** on the same card.
4. If it was a false alarm, click **Mark false alarm** and give a reason. This never loosens a
   rule; it only puts the case in the learning queue.

**Confirm fixed:** the alert leaves the open list; "Alerts open now" returns to 0.

**Record:** the acknowledge and resolve actions are audited automatically
(`alert_acknowledge`, then `alert_resolve`). Write down why it was late (screen not watched, desk
unstaffed) so the manager can fix staffing.

## 4. Suspected personal data in a trace

Example: a patient typed a relative's name or an address into the complaint, and it appears in
Langfuse.

**How you notice:** a reviewer sees it in a Langfuse trace, a learning-queue case or the eval
sessions file.

**Who acts:** admin; tell the project owner.

**Steps**
1. Do not copy the text anywhere (chat, ticket, screenshot).
2. Find the trace id from the session and confirm what is there:
   `cd services/api && uv run python -m app.llm.trace_lookup <trace_id>`.
   The trace metadata lists which kinds of data redaction removed (`redacted_entities`).
3. Delete the trace in the Langfuse web app (open the project, find the trace, delete it). This
   repository has **no delete command** for traces.
4. If the same kind of data keeps getting through, write it down as a redaction gap (risk R-01).
   A fix goes into `services/api/app/llm/redaction.py` with a new test in
   `services/api/tests/test_redaction.py`, and must pass CI and the eval gates.

**Confirm fixed:** `trace_lookup` no longer finds the trace (Langfuse can lag a few minutes).

**Record:** date, trace id, the kind of data (not the data itself), who deleted it. Whether this
must be reported under DPDP is a legal question (see `docs/system_card.md`, regulation note).

## 5. Eval gate failing

**How you notice:** the "Evals (real providers, gates)" workflow fails on GitHub after a push that
changed AI, prompt, safety, eval, golden-set or question-bank files. The AI Governance verdict
line shows a failed gate.

**Who acts:** project owner.

**Steps**
1. See which gate failed: `gh run list --workflow evals.yml --limit 5`, then
   `gh run view <run-id> --log-failed`.
2. Download the report: `gh run download <run-id> --name eval-report` and read the `.md` file.
3. A failed **safety gate** (red-flag recall, summary faithfulness, or false alarms) means the
   change does not ship. Red-flag recall and summary faithfulness can never be waived. Revert or
   fix the change.
4. For another gate, either fix it, or add a waiver to `docs/waivers.md` (owner, expiry date, fix
   plan) and get it reviewed like code.
5. Free check before any paid re-run: `make eval` (scripted provider, no cost).
   A paid re-run (`make eval-real`, capped at ₹40, or re-running the workflow) needs the project
   owner's approval.

**Confirm fixed:** the next evals run passes, or passes with only valid waivers.

**Record:** the failing report name, the cause, and the fixing commit or the waiver id.

## 6. Wrong-routing complaint

**How you notice:** a patient, doctor or staff member says a patient was sent to the wrong clinic.

**Who acts:** front desk (move the patient); manager (review).

**Steps**
1. Front desk: on the Front desk screen, override the clinic with the right one and a reason. This
   moves the booking, is audited and puts the session in the learning queue.
2. Doctor: if the patient is already in the doctor's queue, give a thumbs-down with "wrong clinic"
   and the right clinic.
3. Manager: open **Learning**, find the case, record the correct clinic and a note.
4. To see who decided what, query the audit log (local database), for example:
   `SELECT at, actor_id, role, action, before, after FROM app.audit_log WHERE entity_id = '<session id>' ORDER BY at;`
5. If the routing was suggested by the AI and accepted by staff, check whether staff accept
   without reading (risk R-11).

**Confirm fixed:** the patient is in the right clinic's queue; the case is reviewed.

**Record:** session id, the suggested clinic, the right clinic, who accepted it. The reviewed case
can later become a golden case only after a named approval (`docs/system_card.md`).

## 7. Leaked key

A key, password or database URL was committed, pasted or shown on screen.

**Who acts:** admin; tell the project owner.

**Steps**
1. Treat the key as stolen, even if the commit was removed at once.
2. Create a new key and revoke the old one in the service's own console:
   - `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`: the provider's API keys page.
   - `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`: Langfuse project settings, API keys.
   - `SUPABASE_SECRET_KEY`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_JWT_SECRET`: Supabase project
     settings, API keys.
   - `DATABASE_URL` (Supabase database password): Supabase database settings, reset password.
   - `DEMO_PASSWORD_*`: choose new passwords.
3. Put the new value in your local `.env` with a text editor. Do not echo it in the terminal.
4. Update the GitHub Actions secret without printing it: `gh secret set ANTHROPIC_API_KEY`
   (it asks for the value and does not show it). CI uses `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`,
   `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` and `USD_INR_RATE`.
5. For demo passwords, push the new ones to Supabase Auth:
   `cd services/api && uv run python -m app.auth.demo_users` (passwords come from `.env` and are
   never printed).
6. For the local runtime database role: `make runtime-role` (writes a new password to `.env`;
   value never printed).

**Confirm fixed:** the old key is shown as revoked in the provider console; the free test suite
(`make check`) passes; with approval, one smoke call
(`cd services/api && uv run python -m app.llm.smoke --confirm-real-calls`) works with the new key.

**Record:** which key, when it leaked, where (commit, screen, chat), when it was revoked. Never the
key itself. Automatic secret scanning is **not built** (risk R-14).

## 8. Accidental database change

**How you notice:** data looks wrong, a migration ran that should not have, or someone ran a
command against the wrong database.

**Who acts:** admin.

**Safety built in:** migrations, the seed and the tests use the local Docker database unless the
command has `MIGRATE_TARGET=supabase`. A downgrade against Supabase is refused. `make demo-day`
refuses to run on anything but the local database.

**Steps: local database**
1. The local database lives in memory (tmpfs). Start fresh:
   `docker compose down`, then `make seed` (migrations plus synthetic data, seed 42) and, for a
   demo, `make demo-day`.

**Steps: Supabase**
1. Stop. Do not run a downgrade.
2. See which migration Supabase is on (read-only):
   `cd services/api && MIGRATE_TARGET=supabase uv run alembic current`.
3. Fix forward: write a new migration that puts things right, test it on the local database
   (`make migrate`, `make test`), get it reviewed, then apply it with `MIGRATE_TARGET=supabase`.
4. If data was lost, use Supabase's own backup screen if the project's plan includes backups.
   This repository has no restore script.

**Confirm fixed:** `alembic current` shows the expected head; `make test` passes locally.

**Record:** the command run, the target, the time, and the fixing migration.

## 9. Demo-day reset

Before a demo, or when the demo screens look stale.

**Who acts:** whoever runs the demo.

**Steps**
1. From the project root: `make demo-day`. It starts the local database, runs migrations, clears
   every local intake session and seeds a fresh OPD morning: 21 synthetic patients across all 8
   clinics, 1 emergency alert (not yet acknowledged), 1 urgent alert, 1 override, 1 no-show, 6
   days of history, staff ratings, tomorrow's bookings scored for no-show risk, and the kill
   switch turned off with the primary model first (audited as "demo-day-seed").
2. If the staff accounts' passwords or roles look wrong:
   `cd services/api && uv run python -m app.auth.demo_users`. This resets the four demo accounts
   (front desk, doctor, manager, admin) to the passwords and roles in `.env`. It touches Supabase
   Auth users only, no database rows.
3. In the browser, **sign out and sign in again** on each staff screen. The role is read from the
   sign-in token, so an old token keeps the old role until you sign in again.

**Confirm fixed:** the Front desk screen shows today's queue with one open emergency alert; the
Dashboard shows numbers labelled "Simulated"; the Settings page shows the kill switch off.

**Record:** nothing needed. The seed's actions are audited as "demo-day-seed".
