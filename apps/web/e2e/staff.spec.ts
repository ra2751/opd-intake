import { expect, test, type Page, type Route } from '@playwright/test'

import { checkScreen } from './helpers'
import {
  EVAL_REPORT,
  GOVERNANCE,
  KPIS,
  LEARNING_PANEL,
  MODEL_CARD,
  adminSettings,
  highRisk,
  learningQueue,
} from './manager-mocks'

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
const minutesAgo = (m: number) => new Date(Date.now() - m * 60_000).toISOString()
const UNSURE_NOTE = "Patient wasn't sure about a danger sign – please check"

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
    patient: { name: 'Arjun Nair', age: 55, sex: 'male' },
    complaint: 'Swollen shoulder, cannot lift arm properly',
    follow_up: false,
    suggested_target: 'ORTHO',
    suggested_name: TARGETS[1].name,
    confidence: 0.82,
    low_confidence: false,
    final_target: null,
    final_name: null,
    decision: null,
    decided_by: null,
    override_reason: null,
    needs_review: false,
    review_reason: null,
    review_notes: [],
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
      patient: { name: 'Suresh Patil', age: 50, sex: 'male' },
      complaint: 'Pain in many joints and tiredness',
      suggested_target: 'GM',
      suggested_name: 'General Medicine',
      confidence: null,
      low_confidence: true,
      needs_review: true,
      review_reason: 'low confidence (top ORTHO 0.52); priority: unsure on danger sign: the danger-sign checklist',
      review_notes: ['AI was not sure (below 70%) – please confirm the clinic', UNSURE_NOTE],
      flags: [
        { event_id: 2, rule_id: 'UNSURE-DANGER-SIGN', level: 'urgent', label: UNSURE_NOTE, false_alarm: false, resolved: false },
      ],
    }),
    item({
      session_id: 's-calf',
      created_at: at('09:31'),
      token_no: 'GM-103',
      patient: { name: 'Kavita Joshi', age: 38, sex: 'female' },
      complaint: 'Left calf swollen and sore',
      suggested_target: 'GM',
      suggested_name: 'General Medicine',
      confidence: 0.74,
      needs_review: true,
      review_reason: 'priority: RF-CALFCLOT-01 (calf + swollen)',
      review_notes: ['Urgent sign: Swollen, painful calf – please check'],
      flags: [{ event_id: 3, rule_id: 'RF-CALFCLOT-01', level: 'urgent', label: 'Swollen, painful calf', false_alarm: false, resolved: false }],
    }),
    item({
      session_id: 's-fu',
      created_at: at('09:05'),
      token_no: 'OR-097',
      patient: { name: 'Lakshmi Menon', age: 52, sex: 'female' },
      complaint: 'Knee pain is back, same as before',
      follow_up: true,
      confidence: null,
    }),
    item({
      session_id: 's-acc',
      created_at: at('08:55'),
      token_no: 'CA-099',
      patient: { name: 'Meena Kapoor', age: 59, sex: 'female' },
      complaint: 'Racing heart now and then',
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
      patient: { name: 'Gopal Reddy', age: 64, sex: 'male' },
      complaint: null,
      suggested_target: null,
      suggested_name: null,
      confidence: null,
      slot: null,
      appointment: null,
      flags: [{ event_id: 1, rule_id: 'RF-CHEST-01', level: 'emergency', label: 'Chest pain or pressure', false_alarm: false, resolved: false }],
    }),
  ],
  alerts: [
    {
      event_id: 1, rule_id: 'RF-CHEST-01', level: 'emergency', label: 'Chest pain or pressure', false_alarm: false,
      resolved: false, session_id: 's-em', token_no: null, patient: { name: 'Gopal Reddy', age: 64, sex: 'male' },
      kiosk_location: 'Main entrance kiosk, ground floor', alerted_at: minutesAgo(4), acknowledged_at: null,
      acknowledged_by: null,
    },
    {
      event_id: 3, rule_id: 'RF-CALFCLOT-01', level: 'urgent', label: 'Swollen, painful calf', false_alarm: false,
      resolved: false, session_id: 's-calf', token_no: 'GM-103', patient: { name: 'Kavita Joshi', age: 38, sex: 'female' },
      kiosk_location: 'OPD block kiosk, first floor', alerted_at: minutesAgo(12), acknowledged_at: minutesAgo(10),
      acknowledged_by: 'frontdesk@demo-hospital.test (front desk)',
    },
    {
      event_id: 2, rule_id: 'UNSURE-DANGER-SIGN', level: 'urgent', label: UNSURE_NOTE, false_alarm: false,
      resolved: false, session_id: 's-gm', token_no: 'GM-102', patient: { name: 'Suresh Patil', age: 50, sex: 'male' },
      kiosk_location: 'OPD block kiosk, first floor', alerted_at: minutesAgo(25), acknowledged_at: null,
      acknowledged_by: null,
    },
  ],
  no_shows: [
    { appointment_id: 'ns-1', slot_start: at('08:30'), practitioner_name: 'Asha Rao', target: 'GM', target_name: 'General Medicine', patient_name: 'Kavya Iyer', token_no: 'GM-090' },
  ],
  targets: TARGETS,
}

const NEXT = {
  clinic: 'ORTHO',
  clinic_name: TARGETS[1].name,
  waiting: 3,
  patient: {
    session_id: 's-ortho',
    token_no: 'OR-101',
    patient: { name: 'Arjun Nair', age: 55, sex: 'male' },
    status: 'waiting',
    called_in_at: null,
    confidence: 0.82,
    low_confidence: false,
    follow_up: false,
    last_visit: null,
    feedback_given: false,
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

// The patient after the first one is seen: a follow-up that also went to staff review.
const SECOND = {
  ...NEXT.patient,
  session_id: 's-fu',
  token_no: 'OR-097',
  patient: { name: 'Lakshmi Menon', age: 52, sex: 'female' },
  confidence: null,
  low_confidence: true,
  follow_up: true,
  last_visit: { date: '2026-11-29', clinic: 'ORTHO', clinic_name: TARGETS[1].name },
  slot_start: at('10:40'),
  chief_complaint: 'Knee pain is back, same as before',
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
  await page.route('**/api/staff/red-flag-events/*/acknowledge', (r) => json(r, (record(r), { ok: true })))
  await page.route('**/api/staff/red-flag-events/*/resolve', (r) => json(r, (record(r), { ok: true })))
  await page.route('**/api/staff/appointments/*/undo-no-show', (r) => json(r, (record(r), { ok: true })))
  // The doctor's queue moves: call in -> in the room; seen -> the next patient.
  let step: 'waiting' | 'called_in' | 'next' = 'waiting'
  await page.route('**/api/doctor/next', (r) => {
    if (opts.next) return json(r, opts.next)
    if (step === 'next') return json(r, { ...NEXT, waiting: 2, patient: SECOND })
    return json(r, { ...NEXT, waiting: step === 'called_in' ? 2 : 3, patient: { ...NEXT.patient, status: step, called_in_at: step === 'called_in' ? at('10:31') : null } })
  })
  await page.route('**/api/doctor/sessions/*/call-in', (r) => {
    step = 'called_in'
    return json(r, (record(r), { ok: true }))
  })
  await page.route('**/api/doctor/sessions/*/seen', (r) => {
    step = 'next'
    return json(r, (record(r), { ok: true }))
  })
  await page.route('**/api/doctor/sessions/*/feedback', (r) => json(r, (record(r), { thumbs_up: false })))
  // Manager console (T12 Part B).
  await page.route('**/api/staff/feedback', (r) => json(r, (record(r), { id: 1, score: 4 }), 201))
  await page.route('**/api/manager/kpis', (r) => json(r, KPIS))
  await page.route('**/api/governance/metrics', (r) => json(r, GOVERNANCE))
  const ticks = new Map<string, boolean>()
  await page.route('**/api/manager/noshow/high-risk', (r) => json(r, highRisk(ticks)))
  await page.route('**/api/manager/noshow/*/contacted', (r) => {
    const path = record(r)
    const id = path.split('/')[4]
    ticks.set(id, (r.request().postDataJSON() as { done: boolean }).done)
    return json(r, { appointment_id: id, contacted: ticks.get(id) ? { at: '2026-12-04T17:05:00+05:30', by: 'manager' } : null })
  })
  await page.route('**/api/manager/learning', (r) => json(r, LEARNING_PANEL))
  const reviewed = new Set<string>()
  await page.route('**/api/learning/queue?*', (r) => json(r, learningQueue(reviewed)))
  await page.route('**/api/learning/queue/*/review', (r) => {
    const path = record(r)
    reviewed.add(path.split('/')[4])
    return json(r, { status: 'reviewed' })
  })
  await page.route('**/api/governance/reports/eval', (r) => json(r, EVAL_REPORT))
  await page.route('**/api/governance/reports/model-card', (r) => json(r, MODEL_CARD))
  const admin = { kill: false, first: 'anthropic/claude-haiku-5-5', killChange: null as object | null, modelChange: null as object | null }
  await page.route('**/api/admin/settings', (r) => json(r, adminSettings(admin)))
  await page.route('**/api/admin/kill-switch', (r) => {
    record(r)
    const body = r.request().postDataJSON() as { on: boolean; reason: string }
    admin.killChange = { at: new Date().toISOString(), by: 'a1b2c3d4-uuid', by_email: EMAIL.admin, seed: false, role: 'admin', before: { kill_switch: admin.kill }, after: body }
    admin.kill = body.on
    return json(r, adminSettings(admin))
  })
  await page.route('**/api/admin/model', (r) => {
    record(r)
    const body = r.request().postDataJSON() as { model: string; reason: string }
    admin.modelChange = { at: new Date().toISOString(), by: 'a1b2c3d4-uuid', by_email: EMAIL.admin, seed: false, role: 'admin', before: { active_model: admin.first }, after: body }
    admin.first = body.model
    return json(r, adminSettings(admin))
  })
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
  await expect(page.getByText('Oldest open alert: 25 min')).toBeVisible() // the 25-minute urgent alert
  await expect(page.getByRole('heading', { name: "Today's patients (6)" })).toBeVisible()
  await expect(page.getByText('Chest pain or pressure').first()).toBeVisible()
  await expect(page.getByRole('cell', { name: 'Below 70%', exact: true })).toBeVisible()
  await expect(page.getByRole('cell', { name: '82%', exact: true })).toBeVisible()
  // Plain text: patient, age/sex and complaint; follow-up; emergency rows; review notes.
  const ortho = page.getByRole('row').filter({ hasText: 'OR-101' })
  await expect(ortho).toContainText('Arjun Nair · 55 · Male')
  await expect(ortho).toContainText('Swollen shoulder, cannot lift arm properly')
  await expect(page.getByRole('row').filter({ hasText: 'OR-097' }).getByRole('cell', { name: 'Follow-up', exact: true })).toBeVisible()
  await expect(page.getByRole('rowheader', { name: 'Emergency – no booking' })).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: 'GM-102' })).toContainText(UNSURE_NOTE)
  await expect(page.getByText('priority:', { exact: false })).toHaveCount(0)
  await expect(page.getByRole('cell', { name: 'None', exact: true })).toHaveCount(0)
  // Emergency alert: who, where, a running timer, unacknowledged on top.
  const alertList = page.getByRole('region', { name: 'Alerts (3)' })
  const emergency = alertList.getByRole('listitem').filter({ hasText: 'Chest pain or pressure' })
  await expect(emergency).toContainText('Gopal Reddy · 64 · Male')
  await expect(emergency).toContainText('Emergency – no booking')
  await expect(emergency).toContainText('Where: Main entrance kiosk, ground floor')
  await expect(emergency).toContainText(/Waiting 0[3-9]:\d\d/)
  await expect(alertList.getByRole('listitem').filter({ hasText: 'Swollen, painful calf' })).toContainText(
    'Staff on the way: frontdesk@demo-hospital.test (front desk) at',
  )
  await expect(page.getByText('Accepted by frontdesk@demo-hospital.test (front desk)')).toBeVisible()
  await expect(page.getByText('Signed in as frontdesk@demo-hospital.test (Front desk)')).toBeVisible()
  const nav = page.getByRole('navigation', { name: 'Staff pages' })
  await expect(nav).toContainText('Front desk')
  await expect(nav).not.toContainText('Doctor')
  await expectTokenNotStored(page)
  await checkScreen(page, info, 'S04-desk', 'staff')

  // Acknowledge the emergency (staff on the way), resolve the acknowledged calf alert.
  await emergency.getByRole('button', { name: 'Acknowledge (staff on the way)' }).click()
  await expect(page.getByRole('status')).toHaveText('Acknowledged. Staff on the way.')
  expect(sent['/api/staff/red-flag-events/1/acknowledge']).toHaveLength(1)
  await alertList.getByRole('listitem').filter({ hasText: 'Swollen, painful calf' }).getByRole('button', { name: 'Resolved' }).click()
  await expect(page.getByRole('status')).toHaveText('Resolved. The alert has left the list.')
  expect(sent['/api/staff/red-flag-events/3/resolve']).toHaveLength(1)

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
  await alertList.getByRole('listitem').filter({ hasText: 'Swollen, painful calf' }).getByRole('button', { name: 'Mark false alarm' }).click()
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
  await expect(page.getByRole('heading', { name: "Today's patients (6)" })).toBeVisible()
  const before = calls
  await page.waitForTimeout(5_600)
  expect(calls).toBeGreaterThan(before)
})

test('S09-S11 doctor: own clinic, call in, thumbs-down with reason and clinic, seen, next', async ({ page }, info) => {
  const sent = await mockStaffApi(page)
  await demoSignIn(page, 'Doctor')
  await expect(page).toHaveURL(/\/staff\/doctor$/)
  await expect(page.getByRole('heading', { name: 'Next patient' })).toBeVisible()
  await expect(page.getByText(`${TARGETS[1].name} · 3 patients waiting`)).toBeVisible()
  await expect(page.getByText('Arjun Nair · 55 · Male')).toBeVisible()
  await expect(page.getByText('Appointment 10:30 am')).toBeVisible()
  await expect(page.getByText('82%', { exact: true })).toBeVisible()
  await expect(page.getByText('My shoulder is swollen and I cannot lift my arm properly.')).toBeVisible()
  await expect(page.getByText('about 2 weeks')).toBeVisible()
  await expect(page.getByText('None ticked')).toBeVisible()
  await expect(page.getByText('Did it start after an injury or a fall?')).toBeVisible()
  await expect(page.getByText(NEXT.patient.confirmed_by)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Yes' })).toHaveCount(0) // feedback once called in
  await expectTokenNotStored(page)
  await checkScreen(page, info, 'S09-doctor-card', 'staff')

  await page.getByRole('button', { name: 'Call in' }).click()
  expect(sent['/api/doctor/sessions/s-ortho/call-in']).toHaveLength(1)
  await expect(page.getByRole('heading', { name: 'In your room since 10:31 am' })).toBeVisible()
  await expect(page.getByText(`${TARGETS[1].name} · 2 patients waiting`)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Yes' })).toBeVisible()
  await checkScreen(page, info, 'S09b-doctor-called-in', 'staff')

  await page.getByRole('button', { name: 'No', exact: true }).click()
  await expect(page.getByRole('radiogroup', { name: 'What was wrong?' })).toBeVisible()
  await page.getByRole('button', { name: 'Save feedback' }).click()
  await expect(page.getByText('Please choose a reason.')).toBeVisible()
  await page.getByRole('radio', { name: 'Wrong clinic' }).click()
  const clinics = page.getByRole('radiogroup', { name: 'Which clinic was right?' })
  await expect(clinics.getByRole('radio')).toHaveCount(7) // the 8 targets minus the one it went to
  await page.getByRole('button', { name: 'Save feedback' }).click()
  await expect(page.getByText('Please choose the right clinic.')).toBeVisible()
  await clinics.getByRole('radio', { name: 'Neurology (brain and nerves) - nerves and muscles' }).click()
  await page.getByLabel('Note (optional)').fill('Tingling in the fingers; nerve clinic')
  await expect(page.getByLabel('Note (optional)')).toHaveAccessibleDescription(/Please don't type patient names\./)
  await checkScreen(page, info, 'S10-doctor-thumbs-down', 'staff')
  await page.getByRole('button', { name: 'Save feedback' }).click()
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

  // Seen: the next patient comes up (a follow-up that went to staff review).
  await page.getByRole('button', { name: 'Seen – show next patient' }).click()
  expect(sent['/api/doctor/sessions/s-ortho/seen']).toHaveLength(1)
  await expect(page.getByText('Lakshmi Menon · 52 · Female')).toBeVisible()
  await expect(page.getByText('Follow-up · Last visit 29 Nov 2026, Orthopaedics (bones and joints)')).toBeVisible()
  await expect(page.getByText('Went to staff review (low confidence)')).toBeVisible()
  await expect(page.getByText('Below 70%', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Call in' })).toBeVisible()
  await checkScreen(page, info, 'S11b-doctor-next-follow-up', 'staff')
})

test('S12 doctor: "Should have been urgent" needs no clinic; thumbs-up saves in one tap', async ({ page }) => {
  const sent = await mockStaffApi(page)
  await demoSignIn(page, 'Doctor')
  await page.getByRole('button', { name: 'Call in' }).click()
  await page.getByRole('button', { name: 'No', exact: true }).click()
  await page.getByRole('radio', { name: 'Should have been urgent or emergency' }).click()
  await expect(page.getByRole('radiogroup', { name: 'Which clinic was right?' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Save feedback' }).click()
  await expect(page.getByRole('status')).toBeVisible()
  expect(sent['/api/doctor/sessions/s-ortho/feedback']).toEqual([{ thumbs_up: false, reason_code: 'should_be_urgent' }])
})

test('S12b doctor: thumbs-up saves in one tap', async ({ page }) => {
  const sent = await mockStaffApi(page)
  await demoSignIn(page, 'Doctor')
  await page.getByRole('button', { name: 'Call in' }).click()
  await page.getByRole('button', { name: 'Yes' }).click()
  await expect(page.getByRole('status')).toHaveText('Thank you. Your feedback was saved.')
  expect(sent['/api/doctor/sessions/s-ortho/feedback']).toEqual([{ thumbs_up: true }])
})

test('S13 doctor with nobody waiting', async ({ page }, info) => {
  await mockStaffApi(page, {
    next: { clinic: 'ORTHO', clinic_name: TARGETS[1].name, waiting: 0, patient: null, targets: TARGETS, reasons: REASONS },
  })
  await demoSignIn(page, 'Doctor')
  await expect(page.getByText('No patients waiting in your clinic.', { exact: false })).toBeVisible()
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

test('S15 manager and admin land on the dashboard with their own menu; neither sees the doctor page', async ({ page }, info) => {
  await mockStaffApi(page)
  const managerMenu = ['Dashboard', 'AI Governance', 'No-show list', 'Learning', 'Front desk']
  for (const [role, label, menu] of [
    ['manager', 'Manager', managerMenu],
    ['admin', 'Admin', [...managerMenu, 'Settings']],
  ] as const) {
    await demoSignIn(page, label)
    await expect(page).toHaveURL(/\/staff\/dashboard$/)
    await expect(page.getByText(`Signed in as ${EMAIL[role]} (${label})`)).toBeVisible()
    const nav = page.getByRole('navigation', { name: 'Staff pages' })
    await expect(nav.getByRole('link')).toHaveText([...menu])
    await nav.getByRole('link', { name: 'Front desk' }).click()
    await expect(page.getByRole('heading', { name: 'Front desk', level: 1 })).toBeVisible()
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

test('S15b front desk and doctor menus have only their own page', async ({ page }) => {
  await mockStaffApi(page)
  for (const [label, menu, heading] of [
    ['Front desk', ['Front desk', 'No-show list'], 'Front desk'],
    ['Doctor', ['Doctor'], 'Next patient'],
  ] as const) {
    await demoSignIn(page, label)
    await expect(page.getByRole('heading', { name: heading, level: 1 })).toBeVisible()
    await expect(page.getByRole('navigation', { name: 'Staff pages' }).getByRole('link')).toHaveText([...menu])
    await page.getByRole('button', { name: 'Sign out' }).click()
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

async function openPage(page: Page, name: string) {
  await page.getByRole('navigation', { name: 'Staff pages' }).getByRole('link', { name, exact: true }).click()
}

test('S17 manager dashboard: five KPI cards with trends, simulated values labelled', async ({ page }, info) => {
  await mockStaffApi(page)
  await demoSignIn(page, 'Manager')
  await expect(page.getByRole('heading', { name: 'OPD dashboard', level: 1 })).toBeVisible()
  for (const card of ['Average wait', 'Doctor minutes per consult', 'No-show rate', 'Correct allocation', 'Staff satisfaction'])
    await expect(page.getByRole('heading', { name: card, level: 3 })).toBeVisible()
  await expect(page.getByText('33.2 min')).toBeVisible()
  await expect(page.getByText('Simulated', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('Before the kiosk', { exact: true })).toBeVisible()
  await expect(page.getByRole('table', { name: 'Average wait by day' })).toBeAttached() // for screen readers
  // Status word beside each number (word + icon, never colour alone) and a "so what" line.
  const card = (name: string) => page.getByRole('article').filter({ has: page.getByRole('heading', { name, level: 3 }) })
  await expect(card('Average wait')).toContainText('Improving')
  await expect(card('Doctor minutes per consult')).toContainText('Stable')
  await expect(card('No-show rate')).toContainText('Needs attention')
  await expect(card('Staff satisfaction')).toContainText('Too few days for a trend')
  await expect(card('Average wait')).toContainText('Waited more than 30 min: 19 of 50 patients.')
  await expect(card('Doctor minutes per consult')).toContainText('Consults are 3.7 min shorter than before the kiosk.')
  await expect(card('No-show rate')).toContainText('Missed: 7 of 57 kiosk appointments.')
  await expect(card('Correct allocation')).toContainText('Moved to another clinic by staff: 3 of the last 20 patients.')
  await expect(card('Staff satisfaction')).toContainText('Rated 4 or 5: 19 of 23 ratings.')
  // The no-show model card summary comes from the real scorer state.
  const modelCard = page.getByRole('list', { name: 'No-show model card' })
  await expect(modelCard).toContainText('Status: simple rules in use; the model failed its release gate.')
  await expect(modelCard).toContainText('Limit: a reminder tool only, never used to deny or move care.')
  await checkScreen(page, info, 'S17-manager-dashboard', 'staff')
})

test('S17b dashboard alert numbers link to the front desk', async ({ page }, info) => {
  await mockStaffApi(page)
  await demoSignIn(page, 'Manager')
  const alerts = page.getByRole('region', { name: 'Safety alerts' })
  await expect(alerts.getByRole('link', { name: /Alerts open now\s*2/ })).toBeVisible()
  await expect(alerts.getByRole('link', { name: /Average time to acknowledge\s*2\.6 min/ })).toContainText(
    'Last 7 days, 5 alerts acknowledged.',
  )
  await checkScreen(page, info, 'S17b-manager-dashboard-alerts', 'staff')
  await alerts.getByRole('link', { name: /Alerts open now/ }).click()
  await expect(page).toHaveURL(/\/staff\/desk$/)
  await expect(page.getByRole('heading', { name: 'Front desk', level: 1 })).toBeVisible()
})

test('S18 AI Governance: cost, quality, safety, change and test traffic', async ({ page }, info) => {
  await mockStaffApi(page)
  await demoSignIn(page, 'Manager')
  await openPage(page, 'AI Governance')
  await expect(page.getByRole('heading', { name: 'AI Governance', level: 1 })).toBeVisible()
  const verdict = page.getByRole('region', { name: 'Latest exam' })
  await expect(verdict).toContainText(
    'Latest exam, 4 Dec: all 3 safety gates met; 5 of 9 other gates met; 4 waived until 31 Dec.',
  )
  await expect(verdict.getByRole('link', { name: 'See full report' })).toBeVisible()
  for (const section of ['Cost', 'Quality', 'Safety', 'Change and accountability', 'Test traffic'])
    await expect(page.getByRole('heading', { name: section, level: 2 })).toBeVisible()
  await expect(page.getByText('next_step.v6')).toBeVisible()
  await expect(page.getByText('Last changed by Demo-day seed at', { exact: false })).toBeVisible() // model order
  await expect(page.getByText('Last changed by Admin (admin@demo-hospital.test) at', { exact: false })).toBeVisible()
  await expect(page.getByText('W-02: routing_top1 (expires 2026-12-31, owner project owner)')).toBeVisible()
  await expect(page.getByText('Today: 12')).toBeVisible()
  await expect(page.getByRole('table', { name: 'Eval history (latest scores per gate)' })).toBeVisible()
  await expect(page.getByRole('button', { name: /kill switch/i })).toHaveCount(0) // admin only, on Settings
  await checkScreen(page, info, 'S18-manager-governance', 'staff')
})

test('S18b a failed safety gate is named in the verdict', async ({ page }, info) => {
  await mockStaffApi(page)
  const failed = {
    ...GOVERNANCE,
    verdict: { ...GOVERNANCE.verdict, safety_met: 2, safety_failed: ['Red-flag recall'], failed: ['Same top-1 over 3 runs'] },
  }
  await page.route('**/api/governance/metrics', (route) => route.fulfill({ json: failed }))
  await demoSignIn(page, 'Manager')
  await openPage(page, 'AI Governance')
  await expect(page.getByRole('region', { name: 'Latest exam' })).toContainText(
    'safety gate not met: Red-flag recall; 5 of 9 other gates met; 4 waived until 31 Dec; not met: Same top-1 over 3 runs.',
  )
  await checkScreen(page, info, 'S18b-manager-governance-failed-verdict', 'staff')
})

test('S19 no-show list: reasons, action, and "simple rules in use"', async ({ page }, info) => {
  await mockStaffApi(page)
  await demoSignIn(page, 'Manager')
  await openPage(page, 'No-show list')
  await expect(page.getByRole('heading', { name: 'High-risk tomorrow', level: 1 })).toBeVisible()
  await expect(page.getByText('Model failed its release gate – simple rules in use')).toBeVisible()
  await expect(page.getByRole('cell', { name: 'Kiran Bose', exact: true })).toBeVisible()
  await expect(page.getByText('Send a reminder (SMS or call) today.')).toBeVisible()
  await expect(page.getByText('Contacted so far: 1 of 2 high-risk patients.')).toBeVisible()
  await checkScreen(page, info, 'S19-manager-noshow', 'staff')
})

test('S19c front desk opens the no-show list from its menu and ticks "Done"', async ({ page }, info) => {
  const sent = await mockStaffApi(page)
  await demoSignIn(page, 'Front desk')
  await expect(page).toHaveURL(/\/staff\/desk$/) // still lands on the Front desk
  await openPage(page, 'No-show list')
  await expect(page.getByRole('heading', { name: 'High-risk tomorrow', level: 1 })).toBeVisible()
  await page.getByRole('checkbox', { name: 'Done: Kiran Bose was contacted' }).check()
  await expect(page.getByText('Contacted so far: 2 of 2 high-risk patients.')).toBeVisible()
  expect(sent['/api/manager/noshow/h1/contacted']).toEqual([{ done: true }])
  await checkScreen(page, info, 'S19c-front-desk-noshow', 'staff')
})

test('S19b no-show list: the "Done" tick counts contacted patients and can be undone', async ({ page }, info) => {
  const sent = await mockStaffApi(page)
  await demoSignIn(page, 'Manager')
  await openPage(page, 'No-show list')
  const kiran = page.getByRole('checkbox', { name: 'Done: Kiran Bose was contacted' })
  const farhan = page.getByRole('checkbox', { name: 'Done: Farhan Ali was contacted' })
  await expect(kiran).not.toBeChecked()
  await expect(farhan).toBeChecked()
  await kiran.check()
  await expect(page.getByText('Contacted so far: 2 of 2 high-risk patients.')).toBeVisible()
  await expect(kiran).toBeChecked()
  await checkScreen(page, info, 'S19b-manager-noshow-done', 'staff')
  await farhan.uncheck()
  await expect(page.getByText('Contacted so far: 1 of 2 high-risk patients.')).toBeVisible()
  expect(sent['/api/manager/noshow/h1/contacted']).toEqual([{ done: true }])
  expect(sent['/api/manager/noshow/h2/contacted']).toEqual([{ done: false }])
})

test('S20 learning: panel, high priority first, reviewer marks the correct clinic', async ({ page }, info) => {
  const sent = await mockStaffApi(page)
  await demoSignIn(page, 'Manager')
  await openPage(page, 'Learning')
  await expect(page.getByRole('heading', { name: 'Learning', level: 1 })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Review queue (2)' })).toBeVisible()
  await expect(page.getByRole('status').filter({ hasText: 'waiting' })).toHaveText(
    '9 cases waiting for review, oldest 3 days.',
  )
  const top = page.getByRole('region', { name: 'Why staff moved patients (top 3)' }).getByRole('listitem')
  await expect(top).toHaveText([
    'Staff moved 3 patients because: “Numbness on both sides; nerve clinic first”.',
    'Staff moved 2 patients because: “Known heart patient; cardiology asked to see”.',
  ])
  const first = page.getByRole('listitem').filter({ hasText: 'High priority' }).first()
  await expect(first).toContainText('Fever and body ache for three days')
  await checkScreen(page, info, 'S20-manager-learning', 'staff')
  await page.getByRole('button', { name: 'Review: Burning and numbness in both feet' }).click()
  const dialog = page.getByRole('dialog', { name: 'Review this case' })
  await dialog.getByRole('radio', { name: TARGETS[7].name }).click()
  await dialog.getByLabel('Note (optional)').fill('Nerve clinic was right')
  await checkScreen(page, info, 'S20b-manager-review-dialog', 'staff')
  await dialog.getByRole('button', { name: 'Save review' }).click()
  await expect(page.getByText('Review saved.')).toBeVisible()
  expect(sent['/api/learning/queue/q-override/review']).toEqual([
    { correct_target: 'NEURO_NEUROMUSCULAR', note: 'Nerve clinic was right' },
  ])
  await expect(page.getByRole('heading', { name: 'Review queue (1)' })).toBeVisible()
})

test('S21 report links: latest eval report and the no-show model card', async ({ page }, info) => {
  await mockStaffApi(page)
  await demoSignIn(page, 'Manager')
  await page.getByRole('link', { name: 'See full report' }).click()
  await expect(page.getByRole('heading', { name: 'Latest eval report', level: 1 })).toBeVisible()
  await expect(page.getByText('Result: PASS', { exact: false })).toBeVisible()
  await checkScreen(page, info, 'S21-manager-eval-report', 'staff')
  await page.getByRole('link', { name: 'Back to AI Governance' }).click()
  await page.getByRole('link', { name: 'No-show model card' }).click()
  await expect(page.getByRole('heading', { name: 'No-show model card', level: 1 })).toBeVisible()
  await checkScreen(page, info, 'S21b-manager-model-card', 'staff')
})

test('S22 admin settings: kill switch and model switch need a reason and show the audit', async ({ page }, info) => {
  const sent = await mockStaffApi(page)
  await demoSignIn(page, 'Admin')
  await openPage(page, 'Settings')
  await expect(page.getByRole('heading', { name: 'Settings', level: 1 })).toBeVisible()
  await expect(page.getByText('The kill switch is off. The AI is in use.')).toBeVisible()
  await checkScreen(page, info, 'S22-admin-settings', 'staff')
  await page.getByRole('button', { name: 'Turn kill switch on' }).click()
  const dialog = page.getByRole('dialog', { name: 'Turn the kill switch on?' })
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog.getByText('Please give a reason (at least 3 characters).')).toBeVisible()
  await dialog.getByLabel('Reason for this change').fill('AI provider outage')
  await checkScreen(page, info, 'S22b-admin-kill-switch-dialog', 'staff')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Saved and written to the audit log.')).toBeVisible()
  await expect(page.getByText('The kill switch is ON. The kiosk uses the fixed questionnaire.')).toBeVisible()
  expect(sent['/api/admin/kill-switch']).toEqual([{ on: true, reason: 'AI provider outage' }])
  // A readable name (role and email), never the raw user id.
  await expect(page.getByText(`Last changed by Admin (${EMAIL.admin}) at`, { exact: false }).first()).toBeVisible()
  await expect(page.getByText('a1b2c3d4-uuid', { exact: false })).toHaveCount(0)

  await page.getByRole('button', { name: 'Use openai/gpt-6-luna first' }).click()
  const model = page.getByRole('dialog', { name: 'Try openai/gpt-6-luna first?' })
  await model.getByLabel('Reason for this change').fill('Latency test')
  await model.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Tried first: openai/gpt-6-luna')).toBeVisible()
  expect(sent['/api/admin/model']).toEqual([{ model: 'openai/gpt-6-luna', reason: 'Latency test' }])
  await checkScreen(page, info, 'S22c-admin-settings-changed', 'staff')
})

test('S23 a manager cannot open Settings', async ({ page }, info) => {
  await mockStaffApi(page)
  await demoSignIn(page, 'Manager')
  await expect(page.getByRole('navigation', { name: 'Staff pages' })).not.toContainText('Settings')
  await page.evaluate(() => {
    window.history.pushState({}, '', '/staff/settings')
    window.dispatchEvent(new PopStateEvent('popstate'))
  })
  await expect(page.getByRole('heading', { name: 'This page is not for your role' })).toBeVisible()
  await checkScreen(page, info, 'S23-manager-no-settings', 'staff')
})

test('S24 staff rating widget on the front desk page', async ({ page }, info) => {
  const sent = await mockStaffApi(page)
  await demoSignIn(page, 'Front desk')
  const widget = page.getByRole('region', { name: 'How well is this tool working for you?' })
  await widget.getByRole('button', { name: 'Send rating' }).click()
  await expect(widget.getByText('Please choose a rating.')).toBeVisible()
  await widget.getByRole('radio', { name: '4 out of 5' }).click()
  await widget.getByLabel('Comment (optional)').fill('Alerts are clear')
  await widget.scrollIntoViewIfNeeded()
  await checkScreen(page, info, 'S24-front-desk-rating', 'staff')
  await widget.getByRole('button', { name: 'Send rating' }).click()
  await expect(widget.getByText('Thank you. Your rating was sent.')).toBeVisible()
  expect(sent['/api/staff/feedback']).toEqual([{ score: 4, comment: 'Alerts are clear' }])
})
