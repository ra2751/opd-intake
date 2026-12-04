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
