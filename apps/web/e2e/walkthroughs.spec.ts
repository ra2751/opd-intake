import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { appendFileSync, mkdirSync } from 'node:fs'
import { join } from 'node:path'

import { checkScreen, expectNoPatientDataStored, OUT } from './helpers'

// Five end-to-end paths against the real local API (`npm run e2e:walkthroughs`, which starts
// `python -m app.devserver`: real red-flag rules, checklist, follow-up shortcut, summary and
// HIS booking; only the AI is a free scripted stand-in). Demo patients: app/agent/demo.py.

const NONE = 'None of these'
const NOT_SURE = 'I am not sure about one of these'

/** Records each kiosk API step (path, status, step type) so the evidence shows the real flow. */
function recordSteps(page: Page, info: TestInfo, name: string): () => void {
  const steps: string[] = []
  page.on('response', async (res) => {
    const url = new URL(res.url())
    if (!url.pathname.startsWith('/api/intake/')) return
    let type: string
    try {
      const body = (await res.json()) as { type?: string; status?: string }
      type = body.type ?? body.status ?? ''
    } catch {
      type = '-'
    }
    steps.push(`${url.pathname.split('/').pop()} ${res.status()} ${type}`.trim())
  })
  return () => {
    mkdirSync(OUT, { recursive: true })
    const size = info.project.name.split('-').pop()
    appendFileSync(join(OUT, 'walkthroughs.jsonl'), JSON.stringify({ size, name, steps }) + '\n')
  }
}

async function checkIn(page: Page, phone: string) {
  await page.goto('/')
  await page.getByRole('button', { name: 'Start' }).click()
  await page.getByLabel('Mobile number').fill(phone)
  await page.getByRole('button', { name: 'Send code' }).click()
  await page.getByLabel('Code sent to your mobile').fill('123456')
  await page.getByRole('button', { name: 'Continue' }).click()
}

async function consentAndComplain(page: Page, area: string, text: string) {
  await page.getByRole('button', { name: 'I agree' }).click()
  await page.getByRole('radio', { name: area }).click()
  await page.getByLabel('Tell us in your own words').fill(text)
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByRole('checkbox', { name: NONE })).toBeVisible()
}

async function tick(page: Page, ...signs: string[]) {
  for (const s of signs) await page.getByRole('checkbox', { name: s }).click()
  await page.getByRole('button', { name: 'Continue' }).click()
}

/** Answers bank questions ("No" when offered, else the first option) until the summary shows.
 *  Waits for each question number in turn (the checklist was Question 1), so it never taps a
 *  screen that is still under the loading overlay. */
async function answerUntilSummary(page: Page) {
  const summary = page.getByRole('heading', { name: 'Is this correct?' })
  for (let n = 2; n <= 6; n++) {
    await expect(page.getByText(new RegExp(`^Question ${n}\\b`)).or(summary)).toBeVisible()
    if (await summary.isVisible()) return
    const options = page.locator('main').getByRole('button')
    const free = page.getByRole('button', { name: 'Nothing else' })
    const no = page.getByRole('button', { name: 'No', exact: true })
    if (await free.isVisible()) await free.click()
    else if (await no.isVisible()) await no.click()
    else await options.first().click()
  }
  await expect(summary).toBeVisible()
}

async function expectBooked(page: Page) {
  await expect(page.getByRole('heading', { name: 'You are checked in' })).toBeVisible()
  await expect(page.getByText(/^[A-Z]{2}-\d+$/)).toBeVisible() // token, e.g. OR-336
  await expect(page.getByRole('img', { name: /QR code for token/ })).toBeVisible()
}

test('1 normal patient: shoulder pain, booked with token and QR', async ({ page }, info) => {
  const done = recordSteps(page, info, 'normal')
  await checkIn(page, '90000 10001')
  await consentAndComplain(page, 'Arm, shoulder or hand', 'My right shoulder hurts when I lift my arm.')
  await tick(page, NONE)
  await answerUntilSummary(page)
  await expect(page.getByText(/Danger signs you ticked: none/)).toBeVisible()
  await page.getByRole('button', { name: 'Yes, this is correct' }).click()
  await expectBooked(page)
  await expect(page.getByText('Orthopaedics (bones and joints)')).toBeVisible()
  await checkScreen(page, info, '1-normal-booked', 'walkthroughs')
  await expectNoPatientDataStored(page)
  done()
})

test('2 emergency: chest pain sign ticked, staff alerted, no booking', async ({ page }, info) => {
  const done = recordSteps(page, info, 'emergency')
  await checkIn(page, '90000 10002')
  await consentAndComplain(page, 'Chest', 'Tight chest since this morning.')
  await tick(page, 'Chest pain together with shortness of breath')
  await expect(page.getByRole('heading', { name: 'Staff have been alerted' })).toBeVisible()
  await expect(page.getByText('A staff member is coming to take you to Emergency.')).toBeVisible()
  await expect(page.getByRole('button', { name: /confirm|correct/i })).toHaveCount(0)
  await checkScreen(page, info, '2-emergency', 'walkthroughs')
  await page.getByRole('button', { name: 'Staff: finish' }).click()
  await expect(page.getByRole('heading', { name: 'Welcome' })).toBeVisible()
  done()
})

test('3 follow-up: "Yes", checklist clear, booked straight away', async ({ page }, info) => {
  const done = recordSteps(page, info, 'follow-up')
  await checkIn(page, '90000 10004')
  await expect(
    page.getByRole('heading', { name: /follow-up for your Orthopaedics \(bones and joints\) visit/ }),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Yes' }).click()
  await consentAndComplain(page, 'Leg, hip or foot', 'Knee pain is back, same as before.')
  await tick(page, NONE)
  await expectBooked(page) // no bank questions and no summary on this path
  await expect(page.getByText('Orthopaedics (bones and joints)')).toBeVisible()
  await checkScreen(page, info, '3-follow-up-booked', 'walkthroughs')
  done()
})

test('4 consent declined: sent to the front desk, nothing kept', async ({ page }, info) => {
  const done = recordSteps(page, info, 'consent-declined')
  await checkIn(page, '90000 10003')
  await page.getByRole('button', { name: "I don't agree" }).click()
  await expect(page.getByText('Please go to the front desk. Our staff will help you check in.')).toBeVisible()
  await checkScreen(page, info, '4-consent-declined', 'walkthroughs')
  await expectNoPatientDataStored(page)
  done()
})

test('5 "Not sure" on a danger sign: never treated as No, staff review', async ({ page }, info) => {
  const done = recordSteps(page, info, 'not-sure')
  await checkIn(page, '90000 10005')
  await consentAndComplain(page, 'Leg, hip or foot', 'My knee has been swollen for a week.')
  await tick(page, NOT_SURE)
  await answerUntilSummary(page) // urgent staff priority, but no emergency screen
  await expect(page.getByText(`Danger signs you ticked: ${NOT_SURE}`)).toBeVisible()
  await expect(page.getByText('Our staff will confirm the right clinic for you')).toBeVisible()
  await checkScreen(page, info, '5-not-sure-summary', 'walkthroughs')
  await page.getByRole('button', { name: 'Yes, this is correct' }).click()
  await expectBooked(page)
  done()
})
