import { expect, test, type APIRequestContext, type Page, type TestInfo } from '@playwright/test'
import { appendFileSync, mkdirSync } from 'node:fs'
import { join } from 'node:path'

import { checkScreen, OUT } from './helpers'
import { answerUntilSummary, checkIn, consentAndComplain, expectBooked, NONE, tick } from './kiosk-steps'

// Staff walkthroughs against the real local API (`npm run e2e:walkthroughs`; the devserver runs
// with --local-sign-in so the demo buttons work before the Supabase demo accounts exist, and with
// --demo-day so the screens show a realistic morning). Patients are booked at the kiosk, staff act
// through the staff pages, and the results are read back over the API.

const API = `http://127.0.0.1:${process.env.API_PORT ?? '8000'}`
const GM = 'General Medicine'

test.describe.configure({ mode: 'serial' })

function evidence(info: TestInfo, name: string, data: object) {
  mkdirSync(OUT, { recursive: true })
  appendFileSync(join(OUT, 'walkthroughs-staff.jsonl'), JSON.stringify({ name, ...data }) + '\n')
  void info
}

/** Books a real patient at the kiosk; returns the session id and the token shown. */
async function bookAtKiosk(page: Page, phone: string, area: string, text: string) {
  const created = page.waitForResponse(
    (r) => r.url().endsWith('/api/intake/sessions') && r.request().method() === 'POST',
  )
  await checkIn(page, phone)
  const { session_id } = (await (await created).json()) as { session_id: string }
  const followUp = page.getByRole('button', { name: 'No', exact: true })
  if (await followUp.isVisible().catch(() => false)) await followUp.click()
  await consentAndComplain(page, area, text)
  await tick(page, NONE)
  await answerUntilSummary(page)
  await page.getByRole('button', { name: 'Yes, this is correct' }).click()
  await expectBooked(page)
  const token = (await page.getByText(/^[A-Z]{2}-\d+$/).textContent())!.trim()
  return { sessionId: session_id, token }
}

async function bearer(request: APIRequestContext, role: string): Promise<Record<string, string>> {
  const res = await request.post(`${API}/api/auth/demo-login`, { data: { role } })
  expect(res.ok(), 'demo sign-in (start the devserver with --local-sign-in)').toBeTruthy()
  const { access_token } = (await res.json()) as { access_token: string }
  return { Authorization: `Bearer ${access_token}` }
}

/** The pending learning-queue entry for a session, as the manager sees it, and its place. */
interface LearningItem {
  session_id: string
  reasons: { code: string; text: string }[]
  suggested_target: string | null
  final_target: string | null
  override_reason: string | null
  priority: 'high' | 'normal'
  doctor_reason: string | null
  doctor_note: string | null
}

async function learningItem(
  request: APIRequestContext,
  sessionId: string,
): Promise<LearningItem & { position: number }> {
  const res = await request.get(`${API}/api/learning/queue?limit=200`, {
    headers: await bearer(request, 'manager'),
  })
  expect(res.ok()).toBeTruthy()
  const body = (await res.json()) as { items: LearningItem[] }
  const position = body.items.findIndex((i) => i.session_id === sessionId)
  expect(position, 'session is in the learning queue').toBeGreaterThanOrEqual(0)
  return { ...body.items[position], position }
}

async function signIn(page: Page, label: string) {
  await page.goto('/staff')
  await page.getByRole('button', { name: label, exact: true }).click()
}

test('W1 front desk changes the clinic -> the case appears in the learning queue', async ({ page, request }, info) => {
  const { sessionId, token } = await bookAtKiosk(
    page,
    '90000 10001',
    'Arm, shoulder or hand',
    'My right shoulder hurts when I lift my arm.',
  )
  await signIn(page, 'Front desk')
  await expect(page.getByRole('heading', { name: 'Front desk', level: 1 })).toBeVisible()
  await page.getByRole('button', { name: `Change clinic, Token ${token}` }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('radio', { name: GM, exact: true }).click()
  await dialog.getByLabel('Reason').fill('Fever and aches all over; general check first')
  await checkScreen(page, info, 'W1a-override-dialog', 'walkthroughs-staff')
  await dialog.getByRole('button', { name: 'Save' }).click()
  const row = page.getByRole('row').filter({ hasText: token })
  await expect(row.getByText(`Changed to ${GM}`)).toBeVisible()
  await checkScreen(page, info, 'W1b-desk-after-override', 'walkthroughs-staff')

  const item = await learningItem(request, sessionId)
  expect(item).toBeTruthy()
  expect(item.reasons.map((r) => r.code)).toContain('staff_override')
  expect(item.suggested_target).toBe('ORTHO')
  expect(item.final_target).toBe('GM')
  expect(item.override_reason).toBe('Fever and aches all over; general check first')
  evidence(info, 'override -> learning queue', {
    token,
    session_id: sessionId,
    reasons: item.reasons,
    suggested_target: item.suggested_target,
    final_target: item.final_target,
    override_reason: item.override_reason,
  })
})

test('W2 doctor (own clinic): call in, thumbs-down "Should have been urgent", seen, next patient', async ({ page, request }, info) => {
  await signIn(page, 'Doctor')
  await expect(page.getByRole('heading', { name: 'Next patient' })).toBeVisible()
  await expect(page.getByText(/^Orthopaedics \(bones and joints\) · \d+ patients? waiting$/)).toBeVisible()
  const card = page.getByRole('article')
  const first = (await card.getByText(/^OR-\d+$/).textContent())!.trim()
  await checkScreen(page, info, 'W2a-doctor-card', 'walkthroughs-staff')

  const called = page.waitForResponse((r) => r.url().endsWith('/call-in'))
  await page.getByRole('button', { name: 'Call in' }).click()
  const sessionId = new URL((await called).url()).pathname.split('/')[4]
  await expect(page.getByRole('heading', { name: /^In your room since / })).toBeVisible()
  await page.getByRole('button', { name: 'No', exact: true }).click()
  await page.getByRole('radio', { name: 'Should have been urgent or emergency' }).click()
  await page.getByLabel('Note (optional)').fill('Should have been flagged urgent at the kiosk')
  await checkScreen(page, info, 'W2b-doctor-thumbs-down', 'walkthroughs-staff')
  const saved = page.waitForResponse((r) => r.url().endsWith('/feedback'))
  await page.getByRole('button', { name: 'Save feedback' }).click()
  expect((await saved).ok()).toBeTruthy()
  await expect(page.getByRole('status')).toHaveText('Thank you. Your feedback was saved.')
  await checkScreen(page, info, 'W2c-doctor-saved', 'walkthroughs-staff')

  const seen = page.waitForResponse((r) => r.url().endsWith('/seen'))
  await page.getByRole('button', { name: 'Seen – show next patient' }).click()
  const step = (await (await seen).json()) as { consult_minutes: number; appointment_id: string | null }
  await expect(page.getByRole('button', { name: 'Call in' })).toBeVisible()
  const next = (await card.getByText(/^OR-\d+$/).textContent())!.trim()
  expect(next).not.toBe(first) // the next patient in this clinic
  await checkScreen(page, info, 'W2d-doctor-next-patient', 'walkthroughs-staff')

  const appt = (await (await request.get(`${API}/his/Appointment/${step.appointment_id}`)).json()) as { status: string }
  expect(appt.status).toBe('fulfilled') // arrived at call-in, completed at seen (HIS adapter)
  const item = await learningItem(request, sessionId)
  expect(item.reasons.map((r) => r.code)).toContain('doctor_should_be_urgent')
  expect(item.priority).toBe('high')
  expect(item.doctor_reason).toBe('should_be_urgent')
  expect(item.position).toBe(0) // high priority comes first
  evidence(info, 'doctor call in -> thumbs-down -> seen -> next', {
    session_id: sessionId,
    token: first,
    next_token: next,
    consult_minutes: step.consult_minutes,
    his_status_after_seen: appt.status,
    reasons: item.reasons,
    priority: item.priority,
    queue_position: item.position,
  })
})

test('W4 emergency at the kiosk: the desk acknowledges (staff on the way), then resolves', async ({ page }, info) => {
  await checkIn(page, '90000 10002', '/?kiosk=kiosk-2')
  const followUp = page.getByRole('button', { name: 'No', exact: true })
  if (await followUp.isVisible().catch(() => false)) await followUp.click()
  await consentAndComplain(page, 'Chest', 'Tight chest since this morning.')
  await tick(page, 'Chest pain together with shortness of breath')
  await expect(page.getByRole('heading', { name: 'Staff have been alerted' })).toBeVisible()

  await signIn(page, 'Front desk')
  const alerts = page.getByRole('region', { name: /^Alerts \(\d+\)$/ })
  const alert = alerts
    .getByRole('listitem')
    .filter({ hasText: 'Demo Redflag Patient' })
    .filter({ hasText: 'Where: OPD block kiosk, first floor' })
  await expect(alert).toHaveCount(1)
  await expect(alert).toContainText('Demo Redflag Patient · 61 · Male · Emergency – no booking')
  await expect(alert).toContainText(/Waiting \d\d:\d\d/)
  await checkScreen(page, info, 'W4a-desk-emergency-alert', 'walkthroughs-staff')
  const acked = page.waitForResponse((r) => r.url().endsWith('/acknowledge'))
  await alert.getByRole('button', { name: 'Acknowledge (staff on the way)' }).click()
  const ack = (await (await acked).json()) as { event_id: number; acknowledged_by: string; acknowledged_at: string }
  await expect(alert).toContainText('Staff on the way: frontdesk@demo-hospital.test (front desk) at')
  await expect(alert.getByRole('button', { name: 'Resolved' })).toBeVisible()
  await checkScreen(page, info, 'W4b-desk-acknowledged', 'walkthroughs-staff')
  const resolved = page.waitForResponse((r) => r.url().endsWith('/resolve'))
  await alert.getByRole('button', { name: 'Resolved' }).click()
  const res = (await (await resolved).json()) as { resolved_by: string; resolved_at: string }
  await expect(page.getByRole('status')).toHaveText('Resolved. The alert has left the list.')
  await expect(alert).toHaveCount(0)
  await checkScreen(page, info, 'W4c-desk-resolved', 'walkthroughs-staff')
  evidence(info, 'emergency acknowledge -> resolve', {
    event_id: ack.event_id,
    acknowledged_by: ack.acknowledged_by,
    acknowledged_at: ack.acknowledged_at,
    resolved_by: res.resolved_by,
    resolved_at: res.resolved_at,
  })
})

test('W3 undo no-show for a late arrival', async ({ page, request }, info) => {
  const { sessionId, token } = await bookAtKiosk(
    page,
    '90000 10003',
    'Arm, shoulder or hand',
    'My elbow hurts when I carry a bag.',
  )
  // The HIS marks the appointment as a no-show (what the end-of-slot job does).
  const desk = await bearer(request, 'front_desk')
  const queue = (await (await request.get(`${API}/api/staff/queue`, { headers: desk })).json()) as {
    items: { session_id: string; appointment: { id: string } | null }[]
  }
  const appointmentId = queue.items.find((i) => i.session_id === sessionId)!.appointment!.id
  const marked = await request.patch(`${API}/his/Appointment/${appointmentId}`, { data: { status: 'noshow' } })
  expect(marked.ok()).toBeTruthy()

  await signIn(page, 'Front desk')
  const missed = page.getByRole('listitem').filter({ hasText: `Token ${token}` })
  await expect(missed.getByRole('button', { name: 'Undo no-show' })).toBeVisible()
  await checkScreen(page, info, 'W3a-desk-missed', 'walkthroughs-staff')
  await missed.getByRole('button', { name: 'Undo no-show' }).click()
  await page.getByRole('dialog').getByLabel('Reason').fill('Arrived 25 minutes late, bus delayed')
  await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('status')).toHaveText('Saved.')
  await expect(page.getByRole('listitem').filter({ hasText: `Token ${token}` })).toHaveCount(0)
  await checkScreen(page, info, 'W3b-desk-after-undo', 'walkthroughs-staff')

  const appt = (await (await request.get(`${API}/his/Appointment/${appointmentId}`)).json()) as { status: string }
  expect(appt.status).toBe('arrived')
  evidence(info, 'undo no-show', { token, appointment_id: appointmentId, status_after: appt.status })
})

// T12 Part B: the manager console against the real API.

async function openPage(page: Page, name: string) {
  await page.getByRole('navigation', { name: 'Staff pages' }).getByRole('link', { name, exact: true }).click()
}

interface AdminSettings {
  kill_switch: boolean
  active_model: string
  models: { model: string }[]
  last_changes: Record<'kill_switch' | 'model_switch', { by: string; role: string; before: object; after: { reason?: string } } | null>
}

async function adminSettings(request: APIRequestContext): Promise<AdminSettings> {
  const res = await request.get(`${API}/api/admin/settings`, { headers: await bearer(request, 'admin') })
  expect(res.ok()).toBeTruthy()
  return (await res.json()) as AdminSettings
}

async function changeSetting(page: Page, button: string, dialogTitle: string, reason: string) {
  await page.getByRole('button', { name: button }).click()
  const dialog = page.getByRole('dialog', { name: dialogTitle })
  await dialog.getByLabel('Reason for this change').fill(reason)
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Saved and written to the audit log.')).toBeVisible()
}

test('W5 kill switch: admin turns it on -> the kiosk uses the fixed questionnaire -> audited -> off', async ({ page, request }, info) => {
  await signIn(page, 'Admin')
  await openPage(page, 'Settings')
  await expect(page.getByText('The kill switch is off. The AI is in use.')).toBeVisible()
  await changeSetting(page, 'Turn kill switch on', 'Turn the kill switch on?', 'AI provider outage drill')
  await expect(page.getByText('The kill switch is ON. The kiosk uses the fixed questionnaire.')).toBeVisible()
  await checkScreen(page, info, 'W5a-admin-kill-switch-on', 'walkthroughs-staff')
  const on = await adminSettings(request)
  expect(on.kill_switch).toBe(true)
  expect(on.last_changes.kill_switch).toMatchObject({
    role: 'admin',
    before: { kill_switch: false },
    after: { kill_switch: true, reason: 'AI provider outage drill' },
  })

  try {
    const { sessionId, token } = await bookAtKiosk(page, '90000 10005', 'Arm, shoulder or hand', 'My wrist hurts when I type.')
    await signIn(page, 'Front desk')
    const row = page.getByRole('row').filter({ hasText: token })
    await expect(row.getByText('AI was not used (simple questions) – please confirm the clinic')).toBeVisible()
    await checkScreen(page, info, 'W5b-desk-ai-not-used', 'walkthroughs-staff')
    evidence(info, 'kill switch -> fixed questionnaire', {
      token,
      session_id: sessionId,
      audit: on.last_changes.kill_switch,
    })
  } finally {
    // Always turn the AI back on, even if a step above failed.
    await signIn(page, 'Admin')
    await openPage(page, 'Settings')
    await changeSetting(page, 'Turn kill switch off', 'Turn the kill switch off?', 'Drill finished')
    await expect(page.getByText('The kill switch is off. The AI is in use.')).toBeVisible()
  }
  const off = await adminSettings(request)
  expect(off.kill_switch).toBe(false)
  expect(off.last_changes.kill_switch?.after).toMatchObject({ kill_switch: false, reason: 'Drill finished' })
})

test('W6 model switch: admin tries the fallback first, audited, then switches back', async ({ page, request }, info) => {
  const before = await adminSettings(request)
  const other = before.models.map((m) => m.model).find((m) => m !== before.active_model)!
  await signIn(page, 'Admin')
  await openPage(page, 'Settings')
  await changeSetting(page, `Use ${other} first`, `Try ${other} first?`, 'Latency comparison drill')
  await expect(page.getByText(`Tried first: ${other}`)).toBeVisible()
  await checkScreen(page, info, 'W6a-admin-model-switched', 'walkthroughs-staff')
  const switched = await adminSettings(request)
  expect(switched.active_model).toBe(other)
  expect(switched.last_changes.model_switch).toMatchObject({
    role: 'admin',
    after: { reason: 'Latency comparison drill' },
  })
  await changeSetting(page, `Use ${before.active_model} first`, `Try ${before.active_model} first?`, 'Drill finished')
  await expect(page.getByText(`Tried first: ${before.active_model}`)).toBeVisible()
  expect((await adminSettings(request)).active_model).toBe(before.active_model)
  evidence(info, 'model switch', { from: before.active_model, to: other, audit: switched.last_changes.model_switch })
})

test('W7 reviewer marks a queued case (the W1 override) with the correct clinic and a note', async ({ page, request }, info) => {
  const complaint = 'My right shoulder hurts when I lift my arm.'
  await signIn(page, 'Manager')
  await openPage(page, 'Learning')
  await page.getByRole('button', { name: `Review: ${complaint}` }).first().click()
  const dialog = page.getByRole('dialog', { name: 'Review this case' })
  await dialog.getByRole('radio', { name: 'Orthopaedics (bones and joints)' }).click()
  await dialog.getByLabel('Note (optional)').fill('Shoulder pain on lifting; bone clinic was right')
  await checkScreen(page, info, 'W7a-review-dialog', 'walkthroughs-staff')
  await dialog.getByRole('button', { name: 'Save review' }).click()
  await expect(page.getByText('Review saved.')).toBeVisible()
  await checkScreen(page, info, 'W7b-learning-after-review', 'walkthroughs-staff')

  const res = await request.get(`${API}/api/learning/queue?status=reviewed&limit=200`, {
    headers: await bearer(request, 'manager'),
  })
  const reviewed = ((await res.json()) as { items: (LearningItem & { correct_target: string; note: string; doctor_card: { chief_complaint: string } | null })[] }).items
  const item = reviewed.find((i) => i.doctor_card?.chief_complaint === complaint)
  expect(item, 'the case is now reviewed').toBeTruthy()
  expect(item!.correct_target).toBe('ORTHO')
  expect(item!.note).toBe('Shoulder pain on lifting; bone clinic was right')
  evidence(info, 'reviewer marks a queued case', { session_id: item!.session_id, correct_target: item!.correct_target })
})

test('W8 manager views each dashboard after the walkthroughs', async ({ page }, info) => {
  await signIn(page, 'Manager')
  await expect(page.getByRole('heading', { name: 'OPD dashboard', level: 1 })).toBeVisible()
  await checkScreen(page, info, 'W8a-dashboard', 'walkthroughs-staff')
  await openPage(page, 'AI Governance')
  await expect(page.getByRole('heading', { name: 'Change and accountability', level: 2 })).toBeVisible()
  // W5 and W6 audit, with a readable name: the role and email, never the raw user id.
  await expect(page.getByText(/Last changed by Admin \(admin@demo-hospital\.test\) at/).first()).toBeVisible()
  await expect(page.getByText(/Last changed by [0-9a-f]{8}-/)).toHaveCount(0)
  await checkScreen(page, info, 'W8b-governance', 'walkthroughs-staff')
  await openPage(page, 'No-show list')
  await expect(page.getByRole('heading', { name: 'High-risk tomorrow', level: 1 })).toBeVisible()
  await checkScreen(page, info, 'W8c-noshow', 'walkthroughs-staff')
  await openPage(page, 'Learning')
  await expect(page.getByRole('heading', { name: /^Review queue \(\d+\)$/ })).toBeVisible()
  await checkScreen(page, info, 'W8d-learning', 'walkthroughs-staff')
})

test('W9 front desk (who makes the reminder calls) ticks "Done" on the no-show list, then undoes it', async ({ page, request }, info) => {
  await signIn(page, 'Front desk')
  await openPage(page, 'No-show list')
  const count = page.getByText(/^Contacted so far: \d+ of \d+ high-risk patients\.$/)
  await expect(count).toBeVisible()
  const before = Number((await count.textContent())!.match(/(\d+) of/)![1])
  const first = page.getByRole('checkbox', { name: /^Done: .* was contacted$/ }).first()
  const name = (await first.getAttribute('aria-label'))!
  await first.check()
  await expect(page.getByText(new RegExp(`^Contacted so far: ${before + 1} of`))).toBeVisible()
  await checkScreen(page, info, 'W9a-noshow-done', 'walkthroughs-staff')
  const list = (await (
    await request.get(`${API}/api/manager/noshow/high-risk`, { headers: await bearer(request, 'manager') })
  ).json()) as { contacted: number; high_risk: { patient_name: string; contacted: { by: string } | null }[] }
  expect(list.contacted).toBe(before + 1)
  const ticked = list.high_risk.find((i) => name === `Done: ${i.patient_name} was contacted`)!
  expect(ticked.contacted).not.toBeNull()
  await page.getByRole('checkbox', { name }).uncheck() // a mistake can be undone (also audited)
  await expect(page.getByText(new RegExp(`^Contacted so far: ${before} of`))).toBeVisible()
  evidence(info, 'no-show done tick', { patient: ticked.patient_name, by: ticked.contacted!.by, after_undo: before })
})
