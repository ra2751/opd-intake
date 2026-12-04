import { expect, test, type Page, type Route } from '@playwright/test'

import { checkScreen, expectNoPatientDataStored } from './helpers'

// Every kiosk screen with a mocked API (the replies are copied from the real local API), at
// both sizes. The real end-to-end paths are in walkthroughs.spec.ts.

const SIGNS = [
  'Struggling so badly to breathe that you cannot speak in full sentences',
  'Fainted or passed out',
  'Bleeding heavily, coughing up or vomiting blood, or black or bloody stools',
  'Chest pain that spreads to your arm, jaw, shoulder, neck or back',
  'Chest pain together with shortness of breath',
  'One side of your face has drooped',
  'Slurred speech, or people find it hard to understand you',
  'One side of your body is suddenly weak or numb',
  'A fit (seizure) that is still going on right now',
  'A sudden headache, like the worst headache of your life',
  'A stiff neck, along with a fever or a headache',
  'I am not sure about one of these',
  'None of these',
]
const CHECKLIST = {
  type: 'question',
  question_id: 'danger_screen',
  text: 'Before we continue: do you have any of these right now? Tick all that apply.',
  options: SIGNS,
  multi_select: true,
  kind: 'danger_screen',
  number: 1,
  max_questions: 6,
}
const BANK_Q = {
  type: 'question',
  question_id: 'os_03',
  text: 'Is it worse at night or when you lie on that shoulder?',
  options: ['Yes', 'No', 'Not sure'],
  multi_select: false,
  kind: 'bank',
  number: 2,
  max_questions: 6,
}
const FREE_Q = {
  type: 'question',
  question_id: 'free_text',
  text: 'Is there anything else about how you feel that you would like to tell us?',
  options: null,
  multi_select: false,
  kind: 'free_text',
  number: 4,
  max_questions: 6,
}
const GM_NAME = 'General Medicine'
const SUMMARY = {
  type: 'summary',
  patient_summary: [
    'You told us: "My shoulder is swollen and I cannot lift my arm properly."',
    'Your answers:',
    '- Danger signs you ticked: none',
    '- Is it worse at night or when you lie on that shoulder? Yes',
    '- Did it start after an injury or a fall? No',
    'A staff member will check these details with you.',
  ].join('\n'),
  routed_target: 'ORTHO',
  routed_target_name: 'Orthopaedics (bones and joints)',
  needs_review: true,
}
const BOOKED = {
  type: 'booked',
  token_no: 'OR-336',
  routed_target: 'ORTHO',
  routed_target_name: 'Orthopaedics (bones and joints)',
  slot: { id: 'slot-1', start: '2026-12-04T11:30:00Z', practitioner_name: 'Liam Chatterjee' },
  qr_payload: 'OPD1|session|OR-336|slot-1',
  message: 'You are booked. Please wait to be called by your token number.',
}
const FOLLOW_UP_DETAILS = {
  target: 'ORTHO',
  target_name: 'Orthopaedics (bones and joints)',
  practitioner_name: 'Liam Chatterjee',
  last_visit: '2026-11-29',
}
const FOLLOW_UP = {
  question: 'Is this a follow-up for your Orthopaedics (bones and joints) visit?',
  options: ['Yes', 'No'],
  target: 'ORTHO',
}

interface Mock {
  checkIn?: object
  consent?: object
  complaint?: object
  answers?: object[]
  confirm?: object
  status?: Partial<Record<'checkIn' | 'complaint' | 'answer' | 'confirm', number>>
  delayMs?: number
}

async function mockApi(page: Page, m: Mock) {
  const answers = [...(m.answers ?? [])]
  const reply = async (route: Route, body: object | undefined, status = 200) => {
    if (m.delayMs) await new Promise((r) => setTimeout(r, m.delayMs))
    await route.fulfill({
      status,
      contentType: 'application/json',
      body: JSON.stringify(
        status === 200 ? body : { detail: 'Please go to the front desk; our staff will help you.' },
      ),
    })
  }
  await page.route('**/api/intake/sessions', (r) =>
    reply(r, m.checkIn ?? { session_id: 's1', session_token: 't1', follow_up: null }, m.status?.checkIn),
  )
  await page.route('**/api/intake/sessions/*/consent', (r) =>
    reply(r, m.consent ?? { status: 'consented', message: null, body_areas: [] }),
  )
  await page.route('**/api/intake/sessions/*/follow-up', (r) => reply(r, FOLLOW_UP_DETAILS))
  await page.route('**/api/intake/sessions/*/complaint', (r) =>
    reply(r, m.complaint ?? CHECKLIST, m.status?.complaint),
  )
  await page.route('**/api/intake/sessions/*/answer', (r) =>
    reply(r, answers.shift() ?? SUMMARY, m.status?.answer),
  )
  await page.route('**/api/intake/sessions/*/confirm', (r) =>
    reply(r, m.confirm ?? BOOKED, m.status?.confirm),
  )
}

async function checkInReturning(page: Page) {
  await page.getByRole('button', { name: 'Start' }).click()
  await page.getByLabel('Mobile number').fill('90000 10001')
  await page.getByRole('button', { name: 'Send code' }).click()
  await page.getByLabel('Code sent to your mobile').fill('123456')
  await page.getByRole('button', { name: 'Continue' }).click()
}

async function toComplaint(page: Page) {
  await checkInReturning(page)
  await page.getByRole('button', { name: 'I agree' }).click()
  await expect(page.getByRole('heading', { name: 'What brings you here today?' })).toBeVisible()
}

async function fillComplaint(page: Page) {
  await page.getByRole('radio', { name: 'Arm, shoulder or hand' }).click()
  await page
    .getByLabel('Tell us in your own words')
    .fill('My shoulder is swollen and I cannot lift my arm properly.')
}

test('01 welcome, 02-03 check-in (returning and new)', async ({ page }, info) => {
  await mockApi(page, {})
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Welcome' })).toBeVisible()
  await checkScreen(page, info, '01-welcome')
  await page.getByRole('button', { name: 'Start' }).click()
  await page.getByLabel('Mobile number').fill('90000 10001')
  await page.getByRole('button', { name: 'Send code' }).click()
  await page.getByLabel('Code sent to your mobile').fill('123456')
  await checkScreen(page, info, '02-checkin-returning')
  await page.getByRole('radio', { name: 'I am new here' }).click()
  await page.getByRole('button', { name: 'Register and continue' }).click() // shows field errors
  await expect(page.getByText('Please enter your name.')).toBeVisible()
  await page.getByLabel('Full name').fill('Asha Rao')
  await page.getByLabel('Age in years').fill('42')
  await page.getByRole('radio', { name: 'Female' }).click()
  await page.getByLabel('Mobile number').fill('98765 43210')
  await expect(page.getByText('Please enter your name.')).toHaveCount(0) // fixed, so gone
  await expect(page.getByText('Please choose one.')).toHaveCount(0)
  await checkScreen(page, info, '03-checkin-new')
})

test('04 follow-up, 05 consent, 06 declined', async ({ page }, info) => {
  await mockApi(page, {
    checkIn: { session_id: 's1', session_token: 't1', follow_up: FOLLOW_UP },
    consent: { status: 'declined', message: 'Please go to the front desk', body_areas: [] },
  })
  await page.goto('/')
  await checkInReturning(page)
  await expect(page.getByRole('heading', { name: FOLLOW_UP.question })).toBeVisible()
  await checkScreen(page, info, '04-follow-up')
  await page.getByRole('button', { name: 'Yes' }).click()
  await expect(
    page.getByRole('heading', {
      name: 'Book a follow-up with Orthopaedics (bones and joints) (Liam Chatterjee)?',
    }),
  ).toBeVisible()
  await checkScreen(page, info, '04b-follow-up-confirm')
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByRole('heading', { name: 'Before we start' })).toBeVisible()
  await checkScreen(page, info, '05-consent')
  await page.getByRole('button', { name: "I don't agree" }).click()
  await expect(page.getByText('Please go to the front desk. Our staff will help you check in.')).toBeVisible()
  await checkScreen(page, info, '06-consent-declined')
})

test('07b follow-up: "Anything new since your last visit?"', async ({ page }, info) => {
  await mockApi(page, { checkIn: { session_id: 's1', session_token: 't1', follow_up: FOLLOW_UP } })
  await page.goto('/')
  await checkInReturning(page)
  await page.getByRole('button', { name: 'Yes' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await page.getByRole('button', { name: 'I agree' }).click()
  await expect(page.getByRole('heading', { name: 'Anything new since your last visit?' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'No, just my follow-up' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'What brings you here today?' })).toHaveCount(0)
  await checkScreen(page, info, '07b-anything-new')
  let sent: unknown = null
  await page.route('**/api/intake/sessions/*/complaint', async (r) => {
    sent = r.request().postDataJSON()
    await r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(CHECKLIST) })
  })
  await page.getByRole('button', { name: 'No, just my follow-up' }).click()
  await expect(page.getByRole('checkbox', { name: 'None of these' })).toBeVisible() // safety first
  expect(sent).toEqual({ body_area: 'general', text: 'No, just my follow-up. Nothing new since my last visit.' })
})

test('04c follow-up "Change" goes on as a normal visit', async ({ page }) => {
  let consent: unknown = null
  await mockApi(page, { checkIn: { session_id: 's1', session_token: 't1', follow_up: FOLLOW_UP } })
  await page.route('**/api/intake/sessions/*/consent', async (r) => {
    consent = r.request().postDataJSON()
    await r.fulfill({ status: 200, contentType: 'application/json',
      body: JSON.stringify({ status: 'consented', message: null, body_areas: [] }) })
  })
  await page.goto('/')
  await checkInReturning(page)
  await page.getByRole('button', { name: 'Yes' }).click()
  await page.getByRole('button', { name: 'Change' }).click()
  await page.getByRole('button', { name: 'I agree' }).click()
  await expect(page.getByRole('heading', { name: 'What brings you here today?' })).toBeVisible()
  expect(consent).toEqual({ accepted: true, follow_up_answer: 'no' })
})

test('07 complaint, 08 loading, 09 checklist, 10 question, 11 free text', async ({ page }, info) => {
  await mockApi(page, { answers: [BANK_Q, FREE_Q, SUMMARY], delayMs: 600 })
  await page.goto('/')
  await toComplaint(page)
  await page.getByRole('button', { name: 'Continue' }).click() // shows what is missing
  await expect(page.getByText('Please tap where the problem is.')).toBeVisible()
  await fillComplaint(page)
  await expect(page.getByText('Please tap where the problem is.')).toHaveCount(0) // fixed, so gone
  await expect(page.getByText('57 of 500 characters')).toBeVisible()
  await checkScreen(page, info, '07-complaint')
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByRole('status')).toContainText('One moment') // tap feedback at once
  await checkScreen(page, info, '08-loading')
  await expect(page.getByRole('checkbox', { name: 'Fainted or passed out' })).toBeVisible()
  await page.getByRole('checkbox', { name: 'None of these' }).click()
  await checkScreen(page, info, '09-checklist')
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByText('Question 2')).toBeVisible()
  await checkScreen(page, info, '10-question')
  await page.getByRole('button', { name: 'Yes' }).click()
  await expect(page.getByText('Question 4')).toBeVisible()
  await checkScreen(page, info, '11-free-text')
})

test('12 emergency', async ({ page }, info) => {
  await mockApi(page, { answers: [{ type: 'emergency', message: 'Please stay where you are.' }] })
  await page.goto('/')
  await toComplaint(page)
  await fillComplaint(page)
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByRole('checkbox', { name: SIGNS[3] }).click()
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByRole('heading', { name: 'Staff have been alerted' })).toBeVisible()
  await expect(page.getByText('A staff member is coming to take you to Emergency.')).toBeVisible()
  await expect(page.getByRole('button', { name: /book|confirm/i })).toHaveCount(0) // no booking
  await checkScreen(page, info, '12-emergency')
})

test('13 summary, 14 something wrong, 15-16 booked and done', async ({ page }, info) => {
  await mockApi(page, { answers: [SUMMARY] })
  await page.goto('/')
  await toComplaint(page)
  await fillComplaint(page)
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByRole('checkbox', { name: 'None of these' }).click()
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByRole('heading', { name: 'Is this correct?' })).toBeVisible()
  await checkScreen(page, info, '13-summary')
  await page.getByRole('button', { name: 'Something is wrong' }).click()
  await expect(page.getByRole('heading', { name: 'Let us fix it together' })).toBeVisible()
  await checkScreen(page, info, '14-something-wrong')

  await page.getByRole('button', { name: 'Start again' }).click()
  await toComplaint(page)
  await fillComplaint(page)
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByRole('checkbox', { name: 'None of these' }).click()
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByRole('button', { name: 'Yes, this is correct' }).click()
  await expect(page.getByText('OR-336')).toBeVisible()
  await expect(page.getByRole('img', { name: /QR code for token OR-336/ })).toBeVisible()
  await checkScreen(page, info, '15-booked')
  await expectNoPatientDataStored(page)
  await page.getByRole('button', { name: 'Done' }).click()
  await expect(page.getByRole('heading', { name: 'Welcome' })).toBeVisible()
  await expect(page.getByText('OR-336')).toHaveCount(0)
})

test('13b below the confidence bar: General Medicine, staff confirm', async ({ page }, info) => {
  const low = {
    ...SUMMARY,
    routed_target: 'GM',
    routed_target_name: GM_NAME,
    needs_review: true,
  }
  await mockApi(page, { answers: [low] })
  await page.goto('/')
  await toComplaint(page)
  await fillComplaint(page)
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByRole('checkbox', { name: 'None of these' }).click()
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByText(`We will send you to: ${GM_NAME}`)).toBeVisible()
  await expect(
    page.getByText('Our staff will confirm the right clinic for you before you see the doctor.'),
  ).toBeVisible()
  await expect(page.getByText('Orthopaedics')).toHaveCount(0) // never a specialist clinic
  await checkScreen(page, info, '13b-summary-low-confidence')
})

test('17 error that never dead-ends, 18 network error with retry', async ({ page }, info) => {
  await mockApi(page, { status: { complaint: 503 } })
  await page.goto('/')
  await toComplaint(page)
  await fillComplaint(page)
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByRole('heading', { name: 'Sorry, something went wrong' })).toBeVisible()
  await expect(page.getByText('Please go to the front desk; our staff will help you.')).toBeVisible()
  await checkScreen(page, info, '17-error-front-desk')
  await page.getByRole('button', { name: 'Start again' }).click()
  await expect(page.getByRole('heading', { name: 'Welcome' })).toBeVisible()

  await page.unrouteAll()
  await mockApi(page, {})
  await page.route('**/api/intake/sessions/*/complaint', (r) => r.abort('internetdisconnected'))
  await toComplaint(page)
  await fillComplaint(page)
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByRole('alert')).toContainText('We could not reach our system')
  await checkScreen(page, info, '18-error-network-retry')
  await page.unroute('**/api/intake/sessions/*/complaint')
  await page.route('**/api/intake/sessions/*/complaint', (r) =>
    r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(CHECKLIST) }),
  )
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByRole('checkbox', { name: 'None of these' })).toBeVisible()
})

test('19 help on every screen, 20 "Are you still there?" then privacy reset', async ({ page }, info) => {
  await page.clock.install()
  await mockApi(page, {})
  await page.goto('/')
  await page.getByRole('button', { name: 'Need help? Ask staff' }).click()
  await expect(page.getByRole('dialog', { name: 'A staff member will help you' })).toBeVisible()
  await checkScreen(page, info, '19-help')
  await page.getByRole('button', { name: 'Close' }).click()

  await page.getByRole('button', { name: 'Start' }).click()
  await page.getByLabel('Mobile number').fill('90000 10001')
  await page.clock.runFor(61_000)
  await expect(page.getByRole('dialog', { name: 'Are you still there?' })).toBeVisible()
  await checkScreen(page, info, '20-idle-warning')
  await page.clock.runFor(21_000)
  await expect(page.getByRole('heading', { name: 'Welcome' })).toBeVisible()
  await page.getByRole('button', { name: 'Start' }).click()
  await expect(page.getByLabel('Mobile number')).toHaveValue('') // nothing kept in memory
  await expectNoPatientDataStored(page)
})

test('keyboard only: welcome to complaint', async ({ page }) => {
  await mockApi(page, {})
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Welcome' })).toBeFocused() // announced first
  await page.keyboard.press('Tab') // English
  await page.keyboard.press('Tab') // Start (Hindi is disabled, skipped)
  await expect(page.getByRole('button', { name: 'Start' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'Check in' })).toBeFocused() // announced
  await page.getByLabel('Mobile number').focus()
  await page.keyboard.type('9000010001')
  await page.keyboard.press('Enter')
  await page.keyboard.type('123456')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'Before we start' })).toBeVisible()
})
