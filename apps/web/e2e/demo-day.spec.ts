import { expect, test, type Page } from '@playwright/test'

import { checkScreen } from './helpers'

// Every staff screen per role on a fresh demo morning (the devserver starts with --demo-day),
// before any walkthrough adds patients: real API, screenshot, axe (WCAG 2.2 AA), touch targets
// and overflow at laptop size (1366x768). Read-only: nothing here changes the data.

async function signIn(page: Page, label: string) {
  await page.goto('/staff')
  await page.getByRole('button', { name: label, exact: true }).click()
}

test('D1 front desk on the demo morning', async ({ page }, info) => {
  await signIn(page, 'Front desk')
  await expect(page.getByRole('heading', { name: "Today's patients (21)" })).toBeVisible()
  const alerts = page.getByRole('region', { name: 'Alerts (2)' })
  const items = alerts.getByRole('listitem')
  await expect(items.first()).toContainText('Emergency')
  await expect(items.first()).toContainText(/Waiting \d\d:\d\d/) // unacknowledged, on top
  await expect(items.first()).toContainText('Where: Main entrance kiosk, ground floor')
  await expect(items.nth(1)).toContainText('Urgent')
  await expect(page.getByRole('heading', { name: 'Missed appointments today (1)' })).toBeVisible()
  await expect(page.getByText('priority:', { exact: false })).toHaveCount(0)
  await expect(page.getByRole('cell', { name: 'Follow-up', exact: true })).toHaveCount(3)
  await checkScreen(page, info, 'D1-front-desk', 'demo-day')
})

test('D2 doctor (Orthopaedics) on the demo morning', async ({ page }, info) => {
  await signIn(page, 'Doctor')
  await expect(page.getByText(/^Orthopaedics \(bones and joints\) · \d+ patients waiting$/)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Call in' })).toBeVisible()
  await expect(page.getByText(/^Appointment \d/)).toBeVisible()
  await checkScreen(page, info, 'D2-doctor', 'demo-day')
})

for (const label of ['Manager', 'Admin']) {
  test(`D3 ${label.toLowerCase()} on the demo morning`, async ({ page }, info) => {
    await signIn(page, label)
    await expect(page.getByRole('heading', { name: 'Front desk', level: 1 })).toBeVisible()
    await expect(page.getByRole('heading', { name: "Today's patients (21)" })).toBeVisible()
    await checkScreen(page, info, `D3-${label.toLowerCase()}`, 'demo-day')
  })
}
