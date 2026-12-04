import { expect, test } from '@playwright/test'

import { checkScreen, expectNoPatientDataStored } from './helpers'
import {
  answerUntilSummary,
  checkIn,
  consentAndComplain,
  expectBooked,
  NONE,
  NOT_SURE,
  recordSteps,
  tick,
} from './kiosk-steps'

// Five end-to-end paths against the real local API (`npm run e2e:walkthroughs`, which starts
// `python -m app.devserver`: real red-flag rules, checklist, follow-up shortcut, summary and
// HIS booking; only the AI is a free scripted stand-in). Demo patients: app/agent/demo.py.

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

test('3 follow-up: "Yes", confirm the clinic, "Anything new?", checklist clear, booked', async ({ page }, info) => {
  const done = recordSteps(page, info, 'follow-up')
  await checkIn(page, '90000 10004')
  await expect(
    page.getByRole('heading', { name: /follow-up for your Orthopaedics \(bones and joints\) visit/ }),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Yes' }).click()
  // T12: confirm step names the clinic and the doctor from the last visit.
  await expect(
    page.getByRole('heading', { name: /^Book a follow-up with Orthopaedics \(bones and joints\) \(.+\)\?$/ }),
  ).toBeVisible()
  await checkScreen(page, info, '3a-follow-up-confirm', 'walkthroughs')
  await page.getByRole('button', { name: 'Confirm' }).click()
  await page.getByRole('button', { name: 'I agree' }).click()
  await expect(page.getByRole('heading', { name: 'Anything new since your last visit?' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'What brings you here today?' })).toHaveCount(0)
  await checkScreen(page, info, '3b-anything-new', 'walkthroughs')
  await page.getByRole('button', { name: 'No, just my follow-up' }).click()
  await expect(page.getByRole('checkbox', { name: NONE })).toBeVisible()
  await tick(page, NONE)
  await expectBooked(page) // no bank questions and no summary on this path
  await expect(page.getByText('Orthopaedics (bones and joints)')).toBeVisible()
  await checkScreen(page, info, '3-follow-up-booked', 'walkthroughs')
  done()
})

test('3c follow-up: news typed in is still checked by the red-flag rules', async ({ page }, info) => {
  const done = recordSteps(page, info, 'follow-up-news-red-flag')
  await checkIn(page, '90000 10004')
  await page.getByRole('button', { name: 'Yes' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await page.getByRole('button', { name: 'I agree' }).click()
  await page.getByLabel('Or tell us what is new').fill('Since yesterday my face is drooping on one side.')
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByRole('heading', { name: 'Staff have been alerted' })).toBeVisible()
  await checkScreen(page, info, '3c-follow-up-news-emergency', 'walkthroughs')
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
