import { expect, test, type Page, type Route } from '@playwright/test'

import { checkScreen } from './helpers'

// Every staff screen per role at laptop size (1366x768), with a mocked API: screenshot, axe
// (WCAG 2.2 AA), touch targets and overflow. Also the role guard in the browser: a doctor cannot
// open the front-desk page, and the token never reaches browser storage or the URL.

const TARGETS = [
  { code: 'GM', name: 'General Medicine' },
  { code: 'ORTHO', name: 'Orthopaedics (bones and joints)' },
  { code: 'CARDIO', name: 'Cardiology (heart)' },
  { code: 'NEURO_STROKE', name: 'Neurology (brain and nerves) - stroke' },
  { code: 'NEURO_EPILEPSY', name: 'Neurology (brain and nerves) - fits' },
  { code: 'NEURO_MOVEMENT', name: 'Neurology (brain and nerves) - shaking and movement' },
  { code: 'NEURO_HEADACHE', name: 'Neurology (brain and nerves) - headache' },
  { code: 'NEURO_NEUROMUSCULAR', name: 'Neurology (brain and nerves) - nerves and muscles' },
]
const REASONS = [
  { code: 'wrong_clinic', text: 'Wrong clinic' },
  { code: 'summary_wrong', text: 'Summary missing or wrong info' },
  { code: 'questions_not_useful', text: 'Questions not useful' },
  { code: 'should_be_urgent', text: 'Should have been urgent or emergency' },
  { code: 'other', text: 'Other' },
]
const TODAY = '2026-12-04'
const at = (hhmm: string) => `${TODAY}T${hhmm}:00+05:30`

const EMAIL: Record<string, string> = {
  front_desk: 'frontdesk@demo-hospital.test',
  doctor: 'doctor@demo-hospital.test',
  manager: 'manager@demo-hospital.test',
  admin: 'admin@demo-hospital.test',
}

function item(over: object) {
  return {
    session_id: 's-ortho',
    created_at: at('09:12'),
    status: 'booked',
    token_no: 'OR-101',
    suggested_target: 'ORTHO',
    suggested_name: TARGETS[1].name,
    confidence: 0.82,
    final_target: null,
    final_name: null,
    decision: null,
    decided_by: null,
    override_reason: null,
    needs_review: false,
    review_reason: null,
    slot: { start: at('10:30'), practitioner_name: 'Liam Chatterjee' },
    appointment: { id: 'a1', status: 'booked' },
    flags: [],
    ...over,
  }
}

const QUEUE = {
  date: TODAY,
  items: [
    item({}),
    item({
      session_id: 's-gm',
      created_at: at('09:20'),
      token_no: 'GM-102',
      suggested_target: 'GM',
      suggested_name: 'General Medicine',
      confidence: null,
      needs_review: true,
      review_reason: 'confidence below 70%; priority: unsure on danger sign',
      flags: [
        { event_id: 2, rule_id: 'UNSURE-DANGER-SIGN', level: 'urgent', label: 'Unsure on a danger sign', false_alarm: false },
      ],
    }),
    item({
      session_id: 's-calf',
      created_at: at('09:31'),
      token_no: 'GM-103',
      suggested_target: 'GM',
      suggested_name: 'General Medicine',
      confidence: 0.74,
      needs_review: true,
      review_reason: 'priority: swollen painful calf',
      flags: [{ event_id: 3, rule_id: 'RF-CALFCLOT-01', level: 'urgent', label: 'Swollen, painful calf', false_alarm: false }],
    }),
    item({
      session_id: 's-acc',
      created_at: at('08:55'),
      token_no: 'CA-099',
      suggested_target: 'CARDIO',
      suggested_name: TARGETS[2].name,
      confidence: 0.91,
      decision: 'accepted',
      decided_by: 'frontdesk@demo-hospital.test (front desk)',
      final_target: 'CARDIO',
      final_name: TARGETS[2].name,
    }),
    item({
      session_id: 's-em',
      created_at: at('09:40'),
      status: 'emergency',
      token_no: null,
      suggested_target: null,
      suggested_name: null,
      confidence: null,
      slot: null,
      appointment: null,
      flags: [{ event_id: 1, rule_id: 'RF-CHEST-01', level: 'emergency', label: 'Chest pain or pressure', false_alarm: false }],
    }),
  ],
  alerts: [
    { event_id: 1, rule_id: 'RF-CHEST-01', level: 'emergency', label: 'Chest pain or pressure', false_alarm: false, session_id: 's-em', token_no: null, alerted_at: at('09:40') },
    { event_id: 3, rule_id: 'RF-CALFCLOT-01', level: 'urgent', label: 'Swollen, painful calf', false_alarm: false, session_id: 's-calf', token_no: 'GM-103', alerted_at: at('09:31') },
    { event_id: 2, rule_id: 'UNSURE-DANGER-SIGN', level: 'urgent', label: 'Unsure on a danger sign', false_alarm: false, session_id: 's-gm', token_no: 'GM-102', alerted_at: at('09:20') },
  ],
  no_shows: [
    { appointment_id: 'ns-1', slot_start: at('08:30'), practitioner_name: 'Asha Rao', target: 'GM', target_name: 'General Medicine', patient_name: 'Kavya Iyer', token_no: 'GM-090' },
  ],
  targets: TARGETS,
}

const NEXT = {
  waiting: 3,
  patient: {
    session_id: 's-ortho',
    token_no: 'OR-101',
    slot_start: at('10:30'),
    practitioner_name: 'Liam Chatterjee',
    clinic: 'ORTHO',
    clinic_name: TARGETS[1].name,
    chief_complaint: 'My shoulder is swollen and I cannot lift my arm properly.',
    duration: 'about 2 weeks',
    answers: [
      { question: 'Is it worse at night or when you lie on that shoulder?', answer: 'Yes' },
      { question: 'Did it start after an injury or a fall?', answer: 'No' },
    ],
    danger_signs_ticked: [],
    red_flag_result: null,
    confirmed_by: 'frontdesk@demo-hospital.test (front desk), accepted the suggestion',
  },
  targets: TARGETS,
  reasons: REASONS,
}

interface Sent {
  [path: string]: unknown[]
}

async function mockStaffApi(page: Page, opts: { demo?: boolean; next?: object } = {}) {
  const sent: Sent = {}
  const json = (route: Route, body: unknown, status = 200) =>
    route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
  const record = (route: Route) => {
    const path = new URL(route.request().url()).pathname
    ;(sent[path] ??= []).push(route.request().postDataJSON())
    return path
  }
  await page.route('**/api/auth/config', (r) =>
    json(r, opts.demo === false ? { demo_mode: false, demo_roles: [] } : { demo_mode: true, demo_roles: ['front_desk', 'doctor', 'manager', 'admin'] }),
  )
  await page.route('**/api/auth/demo-login', (r) => {
    const { role } = r.request().postDataJSON() as { role: string }
    record(r)
    return json(r, { access_token: `tok-${role}`, expires_in: 3600, user: { id: role, role, email: EMAIL[role] } })
  })
  await page.route('**/api/auth/login', (r) => {
    record(r)
    return json(r, { detail: 'That email or password is not right.' }, 401)
  })
  await page.route('**/api/staff/queue', (r) => json(r, QUEUE))
  await page.route('**/api/staff/sessions/*/decision', (r) => json(r, (record(r), { ok: true })))
  await page.route('**/api/staff/red-flag-events/*/false-alarm', (r) => json(r, (record(r), { ok: true })))
  await page.route('**/api/staff/appointments/*/undo-no-show', (r) => json(r, (record(r), { ok: true })))
  await page.route('**/api/doctor/next', (r) => json(r, opts.next ?? NEXT))
  await page.route('**/api/doctor/sessions/*/feedback', (r) => json(r, (record(r), { thumbs_up: false })))
  return sent
}

async function demoSignIn(page: Page, roleLabel: string) {
  await page.goto('/staff')
  await expect(page.getByRole('heading', { name: 'Demo: sign in as…' })).toBeVisible()
  await page.getByRole('button', { name: roleLabel, exact: true }).click()
}

async function expectTokenNotStored(page: Page) {
  const stored = await page.evaluate(() => ({
    local: window.localStorage.length,
    session: window.sessionStorage.length,
    cookies: document.cookie,
    search: window.location.search,
  }))
  expect(stored).toEqual({ local: 0, session: 0, cookies: '', search: '' })
}

test('S01 sign-in page with demo buttons, and a wrong password', async ({ page }, info) => {
  const sent = await mockStaffApi(page)
  await page.goto('/staff/desk')
  await expect(page).toHaveURL(/\/staff\/login$/) // signed out: every staff page goes to sign-in
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
  for (const label of ['Front desk', 'Doctor', 'Manager', 'Admin'])
    await expect(page.getByRole('button', { name: label, exact: true })).toBeVisible()
  await checkScreen(page, info, 'S01-login-demo', 'staff')

  await page.getByLabel('Email').fill('someone@demo-hospital.test')
  await page.getByLabel('Password').fill('wrong-password')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('alert')).toContainText('We could not sign you in')
  expect(sent['/api/auth/login']).toHaveLength(1)
  await checkScreen(page, info, 'S02-login-failed', 'staff')
})

test('S03 demo buttons are hidden when demo mode is off', async ({ page }, info) => {
  await mockStaffApi(page, { demo: false })
  await page.goto('/staff/login')
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
  await expect(page.getByText('Demo: sign in as…')).toHaveCount(0)
  await checkScreen(page, info, 'S03-login-production', 'staff')
})

test('S04-S07 front desk: alerts, live queue, change clinic, false alarm, undo no-show', async ({ page }, info) => {
  const sent = await mockStaffApi(page)
  await demoSignIn(page, 'Front desk')
  await expect(page).toHaveURL(/\/staff\/desk$/)
  await expect(page.getByRole('heading', { name: 'Front desk', level: 1 })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Alerts (3)' })).toBeVisible()
  await expect(page.getByRole('heading', { name: "Today's patients (5)" })).toBeVisible()
  await expect(page.getByText('Chest pain or pressure').first()).toBeVisible()
  await expect(page.getByRole('cell', { name: 'Below 70%', exact: true })).toBeVisible()
  await expect(page.getByRole('cell', { name: '82%', exact: true })).toBeVisible()
  await expect(page.getByText('Accepted by frontdesk@demo-hospital.test (front desk)')).toBeVisible()
  await expect(page.getByText('Signed in as frontdesk@demo-hospital.test (Front desk)')).toBeVisible()
  const nav = page.getByRole('navigation', { name: 'Staff pages' })
  await expect(nav).toContainText('Front desk')
  await expect(nav).not.toContainText('Doctor')
  await expectTokenNotStored(page)
  await checkScreen(page, info, 'S04-desk', 'staff')

  // Change clinic (override) with a reason.
  await page.getByRole('button', { name: 'Change clinic, Token OR-101' }).click()
  const dialog = page.getByRole('dialog', { name: 'Change the clinic for token OR-101' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('radio', { name: TARGETS[1].name })).toBeDisabled() // the suggestion itself
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog.getByText('Please choose a different clinic.')).toBeVisible()
  await expect(dialog.getByText('Please give a reason (at least 3 characters).')).toBeVisible()
  await dialog.getByRole('radio', { name: 'Neurology (brain and nerves) - nerves and muscles' }).click()
  await dialog.getByLabel('Reason').fill('Numbness down the arm; nerve clinic first')
  await checkScreen(page, info, 'S05-desk-change-clinic', 'staff')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog).toBeHidden()
  await expect(page.getByRole('status')).toHaveText('Saved.')
  expect(sent['/api/staff/sessions/s-ortho/decision']).toEqual([
    { action: 'override', target: 'NEURO_NEUROMUSCULAR', reason: 'Numbness down the arm; nerve clinic first' },
  ])

  // Accept in one tap.
  await page.getByRole('button', { name: 'Accept: General Medicine, Token GM-102' }).click()
  await expect(page.getByRole('status')).toContainText('Token GM-102')
  expect(sent['/api/staff/sessions/s-gm/decision']).toEqual([{ action: 'accept' }])

  // Mark an urgent alert as a false alarm.
  await page.getByRole('listitem').filter({ hasText: 'Swollen, painful calf' }).getByRole('button', { name: 'Mark false alarm' }).click()
  const fa = page.getByRole('dialog', { name: 'Mark this alert as a false alarm?' })
  await fa.getByLabel('Reason').fill('Calf swelling is from an old sprain, checked at desk')
  await checkScreen(page, info, 'S06-desk-false-alarm', 'staff')
  await fa.getByRole('button', { name: 'Save' }).click()
  await expect(fa).toBeHidden()
  expect(sent['/api/staff/red-flag-events/3/false-alarm']).toEqual([
    { reason: 'Calf swelling is from an old sprain, checked at desk' },
  ])

  // Undo a no-show for a late arrival.
  await page.getByRole('button', { name: 'Undo no-show' }).click()
  const undo = page.getByRole('dialog', { name: 'Mark Kavya Iyer as arrived?' })
  await undo.getByLabel('Reason').fill('Arrived 20 minutes late, traffic')
  await checkScreen(page, info, 'S07-desk-undo-no-show', 'staff')
  await undo.getByRole('button', { name: 'Save' }).click()
  await expect(undo).toBeHidden()
  expect(sent['/api/staff/appointments/ns-1/undo-no-show']).toEqual([{ reason: 'Arrived 20 minutes late, traffic' }])
})

test('S08 the queue refreshes on its own every 5 seconds', async ({ page }) => {
  await mockStaffApi(page)
  let calls = 0
  page.on('request', (r) => {
    if (r.url().endsWith('/api/staff/queue')) calls += 1
  })
  await demoSignIn(page, 'Front desk')
  await expect(page.getByRole('heading', { name: "Today's patients (5)" })).toBeVisible()
  const before = calls
  await page.waitForTimeout(5_600)
  expect(calls).toBeGreaterThan(before)
})

test('S09-S11 doctor: next-patient card, thumbs-down with reason and clinic', async ({ page }, info) => {
  const sent = await mockStaffApi(page)
  await demoSignIn(page, 'Doctor')
  await expect(page).toHaveURL(/\/staff\/doctor$/)
  await expect(page.getByRole('heading', { name: 'Next patient' })).toBeVisible()
  await expect(page.getByText('3 patients waiting')).toBeVisible()
  await expect(page.getByText('My shoulder is swollen and I cannot lift my arm properly.')).toBeVisible()
  await expect(page.getByText('about 2 weeks')).toBeVisible()
  await expect(page.getByText('None ticked')).toBeVisible()
  await expect(page.getByText('Did it start after an injury or a fall?')).toBeVisible()
  await expect(page.getByText(NEXT.patient.confirmed_by)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Yes' })).toBeVisible()
  await expectTokenNotStored(page)
  await checkScreen(page, info, 'S09-doctor-card', 'staff')

  await page.getByRole('button', { name: 'No', exact: true }).click()
  await expect(page.getByRole('radiogroup', { name: 'What was wrong?' })).toBeVisible()
  await page.getByRole('button', { name: 'Save and show next patient' }).click()
  await expect(page.getByText('Please choose a reason.')).toBeVisible()
  await page.getByRole('radio', { name: 'Wrong clinic' }).click()
  const clinics = page.getByRole('radiogroup', { name: 'Which clinic was right?' })
  await expect(clinics.getByRole('radio')).toHaveCount(7) // the 8 targets minus the one it went to
  await page.getByRole('button', { name: 'Save and show next patient' }).click()
  await expect(page.getByText('Please choose the right clinic.')).toBeVisible()
  await clinics.getByRole('radio', { name: 'Neurology (brain and nerves) - nerves and muscles' }).click()
  await page.getByLabel('Note (optional)').fill('Tingling in the fingers; nerve clinic')
  await expect(page.getByText("Please don't type patient names.")).toBeVisible()
  await checkScreen(page, info, 'S10-doctor-thumbs-down', 'staff')
  await page.getByRole('button', { name: 'Save and show next patient' }).click()
  await expect(page.getByRole('status')).toHaveText('Thank you. Your feedback was saved.')
  expect(sent['/api/doctor/sessions/s-ortho/feedback']).toEqual([
    {
      thumbs_up: false,
      reason_code: 'wrong_clinic',
      correct_target: 'NEURO_NEUROMUSCULAR',
      note: 'Tingling in the fingers; nerve clinic',
    },
  ])
  await checkScreen(page, info, 'S11-doctor-saved', 'staff')
})

test('S12 doctor: "Should have been urgent" needs no clinic; thumbs-up saves in one tap', async ({ page }) => {
  const sent = await mockStaffApi(page)
  await demoSignIn(page, 'Doctor')
  await page.getByRole('button', { name: 'No', exact: true }).click()
  await page.getByRole('radio', { name: 'Should have been urgent or emergency' }).click()
  await expect(page.getByRole('radiogroup', { name: 'Which clinic was right?' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Save and show next patient' }).click()
  await expect(page.getByRole('status')).toBeVisible()
  expect(sent['/api/doctor/sessions/s-ortho/feedback']).toEqual([{ thumbs_up: false, reason_code: 'should_be_urgent' }])
  await page.getByRole('button', { name: 'Yes' }).click()
  await expect.poll(() => sent['/api/doctor/sessions/s-ortho/feedback']?.length).toBe(2)
  expect(sent['/api/doctor/sessions/s-ortho/feedback'][1]).toEqual({ thumbs_up: true })
})

test('S13 doctor with nobody waiting', async ({ page }, info) => {
  await mockStaffApi(page, { next: { waiting: 0, patient: null, targets: TARGETS, reasons: REASONS } })
  await demoSignIn(page, 'Doctor')
  await expect(page.getByText('No patients waiting.', { exact: false })).toBeVisible()
  await checkScreen(page, info, 'S13-doctor-empty', 'staff')
})

test('S14 role guard: a doctor cannot open the front-desk page', async ({ page }, info) => {
  const sent = await mockStaffApi(page)
  let queueCalls = 0
  page.on('request', (r) => {
    if (r.url().endsWith('/api/staff/queue')) queueCalls += 1
  })
  await demoSignIn(page, 'Doctor')
  await expect(page.getByRole('heading', { name: 'Next patient' })).toBeVisible()
  // Open the front-desk page by its address (client-side navigation keeps the in-memory sign-in).
  await page.evaluate(() => {
    window.history.pushState({}, '', '/staff/desk')
    window.dispatchEvent(new PopStateEvent('popstate'))
  })
  await expect(page.getByRole('heading', { name: 'This page is not for your role' })).toBeVisible()
  await expect(page.getByRole('heading', { name: "Today's patients", exact: false })).toHaveCount(0)
  expect(queueCalls).toBe(0)
  expect(sent['/api/staff/sessions/s-ortho/decision']).toBeUndefined()
  await checkScreen(page, info, 'S14-doctor-no-access', 'staff')
  await page.getByRole('button', { name: 'Go to Doctor' }).click()
  await expect(page.getByRole('heading', { name: 'Next patient' })).toBeVisible()
})

test('S15 manager and admin see the front desk; neither sees the doctor page', async ({ page }, info) => {
  await mockStaffApi(page)
  for (const [role, label] of [
    ['manager', 'Manager'],
    ['admin', 'Admin'],
  ] as const) {
    await demoSignIn(page, label)
    await expect(page).toHaveURL(/\/staff\/desk$/)
    await expect(page.getByText(`Signed in as ${EMAIL[role]} (${label})`)).toBeVisible()
    const nav = page.getByRole('navigation', { name: 'Staff pages' })
    await expect(nav).not.toContainText('Doctor')
    await page.evaluate(() => {
      window.history.pushState({}, '', '/staff/doctor')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })
    await expect(page.getByRole('heading', { name: 'This page is not for your role' })).toBeVisible()
    await checkScreen(page, info, `S15-${role}-no-doctor-page`, 'staff')
    await page.getByRole('button', { name: 'Sign out' }).click()
    await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
  }
})

test('S16 sign out forgets the sign-in', async ({ page }) => {
  await mockStaffApi(page)
  await demoSignIn(page, 'Front desk')
  await expect(page.getByRole('heading', { name: 'Front desk', level: 1 })).toBeVisible()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page).toHaveURL(/\/staff\/login$/)
  await page.goto('/staff/desk') // a full reload: nothing was kept, so sign-in again
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
})
