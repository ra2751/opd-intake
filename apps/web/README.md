# apps/web

React + Vite + TypeScript app: the patient kiosk at `/` (T11, no sign-in) and the staff pages
under `/staff` (T12: sign-in, front desk, doctor).

## Run it

```bash
npm install
# terminal 1: the real intake API + simulated HIS on :8000, with a free scripted AI stand-in
cd ../../services/api && uv run python -m app.devserver
#   add --local-sign-in to try the staff pages before the Supabase demo accounts exist, and
#   --demo-day (or run `make demo-day` first) for a realistic morning of 21 patients
# terminal 2: the kiosk on http://localhost:5173 (calls to /api go to :8000)
npm run dev
```

Demo patients (code `123456`): `90000 10001` normal, `90000 10002` chest pain (emergency),
`90000 10003` ambiguous, `90000 10004` follow-up (Orthopaedics 5 days ago), `90000 10005`,
`90000 10006`.

## Checks

```bash
npm run lint
npm run typecheck
npm test                 # Vitest: state machine, idle reset, privacy, checklist rules
npm run build
npm run e2e:screens      # every screen at 1080x1920 and 1366x768, mocked API: axe WCAG 2.2 AA,
                         # touch targets >= 48 px, no sideways scrolling (runs in CI)
                         # plus every staff screen per role at 1366x768 (e2e/staff.spec.ts)
npm run e2e:walkthroughs # against the local API on a fresh demo morning (local only;
                         # API_PORT=8001 if :8000 is busy). First every staff screen per role on
                         # the demo data (e2e/demo-day.spec.ts). Kiosk: normal, emergency,
                         # follow-up (confirm + "Anything new?"), consent declined, "Not sure".
                         # Staff: override -> learning queue; doctor call in -> thumbs-down
                         # (high priority) -> seen -> next; emergency acknowledge -> resolve;
                         # undo no-show
```

Screenshots and accessibility results go to `e2e-output/` (not committed). The devserver and
`make test` share the local database, and the integration tests clear it: restart the devserver
after `make test` (it seeds the demo patients when it starts).

## How the kiosk is built

- `src/kiosk/state.ts`: one reducer is the whole flow. The session token lives only in memory;
  "reset" (Done, Start again, or the idle timer) throws it and every screen detail away.
- `src/kiosk/useIdle.ts`: after 60 s without a touch it asks "Are you still there?", then clears
  everything 20 s later. Paused on the welcome and emergency screens and while waiting.
- Privacy: no router, no browser storage, no cookies, `autocomplete="off"`, query cache cleared
  on reset. Nothing about the patient is ever in the URL.
- Errors never dead-end: a network error keeps the patient on the screen with "Try again"; any
  other error shows the API's own message (for example "please go to the front desk") with
  "Start again". The fixed fallback questionnaire comes from the API, not the browser.
- Design tokens are in `src/index.css` (`@theme`). Kiosk buttons are 64 px tall (80 px on the
  portrait kiosk, where the root font grows to 125%). No gradients, no emoji.
- Strings are in `src/i18n/locales/en.ts` (typed keys). Hindi is listed but switched off until
  the translation is reviewed.

## How the staff pages are built

- `src/staff/router.ts`: a tiny path router (no dependency). Staff URLs never carry patient data.
- `src/staff/guard.ts`: which role opens which page (front desk: front_desk, manager, admin;
  doctor: doctor). Another role gets "This page is not for your role", and the API refuses it too.
- `src/staff/auth.tsx`: the sign-in token is kept in memory only (no browser storage, no cookies);
  it is dropped on sign-out, at expiry, and on any 401.
- `src/staff/Login.tsx`: email and password, plus "Demo: sign in as…" buttons only when the API
  says demo mode is on (`DEMO_MODE=true`, never in production). Passwords stay on the server.
- `src/staff/Desk.tsx`: alerts (emergency red, urgent amber) with the patient, age/sex, kiosk
  location and time since the alert (a running clock while an emergency waits), "Acknowledge (staff
  on the way)" -> "Resolved", and "Mark false alarm"; today's queue (polled every 5 s) with patient,
  complaint, plain-English review notes and Accept / Change clinic; missed appointments with "Undo
  no-show".
  Every action asks for a reason with the hint "Please don't type patient names."
- `src/staff/Doctor.tsx`: the doctor's own clinic queue: the next patient's card (name, age, sex,
  appointment time, AI confidence, follow-up and staff-review badges), "Call in" -> "Seen – show next
  patient", and once called in "Right clinic?" with thumb icons and the words Yes / No (no emoji).
  No asks for one reason; "Wrong clinic" also asks for the right one.
- The kiosk sends its id (`?kiosk=kiosk-2` on its start URL, or `VITE_KIOSK_ID`; default
  `kiosk-1`) so an emergency alert says where the patient is.
