import { expect, test, type Page } from '@playwright/test'

import { checkScreen } from './helpers'

// Every staff screen per role on a fresh demo morning (the devserver starts with --demo-day),
// before any walkthrough adds patients: real API, screenshot, axe (WCAG 2.2 AA), touch targets
// and overflow at laptop size (1366x768). Read-only: nothing here changes the data. Every page
// each role can open: front desk, doctor, and the manager/admin console (T12 Part B).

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
  await expect(page.getByText(/^Oldest open alert: \d+ min$/)).toBeVisible()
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

async function openPage(page: Page, name: string) {
  await page.getByRole('navigation', { name: 'Staff pages' }).getByRole('link', { name, exact: true }).click()
}

const MANAGER_MENU = ['Dashboard', 'AI Governance', 'No-show list', 'Learning', 'Front desk']

for (const [label, menu] of [
  ['Manager', MANAGER_MENU],
  ['Admin', [...MANAGER_MENU, 'Settings']],
] as const) {
  test(`D3 ${label.toLowerCase()} lands on the dashboard with their own menu`, async ({ page }, info) => {
    await signIn(page, label)
    await expect(page).toHaveURL(/\/staff\/dashboard$/)
    await expect(page.getByRole('navigation', { name: 'Staff pages' }).getByRole('link')).toHaveText([...menu])
    await expect(page.getByRole('heading', { name: 'OPD dashboard', level: 1 })).toBeVisible()
    for (const card of ['Average wait', 'Doctor minutes per consult', 'No-show rate', 'Correct allocation', 'Staff satisfaction'])
      await expect(page.getByRole('heading', { name: card, level: 3 })).toBeVisible()
    await expect(page.getByText('Simulated', { exact: true }).first()).toBeVisible() // demo data is labelled
    // Every card says Improving, Stable or Needs attention (or too few days), and a "so what" line.
    await expect(page.getByText(/^(Improving|Stable|Needs attention|Too few days for a trend)/)).toHaveCount(5)
    await expect(page.getByText(/^Waited more than 30 min: \d+ of \d+ patients\.$/)).toBeVisible()
    await expect(page.getByText(/^Moved to another clinic by staff: \d+ of the last \d+ patients\.$/)).toBeVisible()
    const alerts = page.getByRole('region', { name: 'Safety alerts' })
    await expect(alerts.getByRole('link', { name: /Alerts open now\s*2/ })).toBeVisible() // the morning's 2
    await expect(page.getByText('Status: simple rules in use;', { exact: false }).or(page.getByText(/^Status: model /))).toBeVisible()
    await checkScreen(page, info, `D3-${label.toLowerCase()}-dashboard`, 'demo-day')
    await openPage(page, 'Front desk')
    await expect(page.getByRole('heading', { name: "Today's patients (21)" })).toBeVisible()
    await checkScreen(page, info, `D3b-${label.toLowerCase()}-front-desk`, 'demo-day')
  })
}

test('D4 manager: AI Governance on the demo morning', async ({ page }, info) => {
  await signIn(page, 'Manager')
  await openPage(page, 'AI Governance')
  for (const section of ['Cost', 'Quality', 'Safety', 'Change and accountability', 'Test traffic'])
    await expect(page.getByRole('heading', { name: section, level: 2 })).toBeVisible()
  await expect(page.getByText('next_step.v6')).toBeVisible()
  await expect(page.getByRole('table', { name: 'Eval history (latest scores per gate)' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Latest exam' })).toContainText(/^Latest exam, \d+ \w+: all 3 safety gates met/)
  await checkScreen(page, info, 'D4-manager-governance', 'demo-day')
})

test('D5 manager: high-risk tomorrow on the demo morning', async ({ page }, info) => {
  await signIn(page, 'Manager')
  await openPage(page, 'No-show list')
  await expect(page.getByRole('heading', { name: 'High-risk tomorrow', level: 1 })).toBeVisible()
  await expect(page.getByText(/appointments booked; \d+ high risk\./)).toBeVisible()
  await expect(page.getByText(/^Contacted so far: 0 of \d+ high-risk patients\.$/)).toBeVisible()
  await checkScreen(page, info, 'D5-manager-noshow', 'demo-day')
})

test('D6 manager: learning panel and review queue on the demo morning', async ({ page }, info) => {
  await signIn(page, 'Manager')
  await openPage(page, 'Learning')
  await expect(page.getByRole('heading', { name: 'Learning', level: 1 })).toBeVisible()
  await expect(page.getByRole('heading', { name: /^Review queue \(\d+\)$/ })).toBeVisible()
  await expect(page.getByText(/^\d+ cases? waiting for review, (oldest \d+ days|the oldest from today)\.$/)).toBeVisible()
  await expect(page.getByText(/^Staff moved \d+ patients? because: “/).first()).toBeVisible()
  await checkScreen(page, info, 'D6-manager-learning', 'demo-day')
})

test('D7 manager: eval report and no-show model card', async ({ page }, info) => {
  await signIn(page, 'Manager')
  await page.getByRole('link', { name: 'See full report' }).first().click()
  await expect(page.getByRole('heading', { name: 'Latest eval report', level: 1 })).toBeVisible()
  await expect(page.getByText(/real-[0-9a-f]{7}/).first()).toBeVisible()
  await checkScreen(page, info, 'D7-manager-eval-report', 'demo-day')
  await page.getByRole('link', { name: 'Back to AI Governance' }).click()
  await page.getByRole('link', { name: 'No-show model card' }).click()
  await expect(page.getByRole('heading', { name: 'No-show model card', level: 1 })).toBeVisible()
  await checkScreen(page, info, 'D7b-manager-model-card', 'demo-day')
})

test('D8 admin: settings on the demo morning (kill switch off, primary model first)', async ({ page }, info) => {
  await signIn(page, 'Admin')
  await openPage(page, 'Settings')
  await expect(page.getByText('The kill switch is off. The AI is in use.')).toBeVisible()
  await expect(page.getByText('Tried first: anthropic/claude-haiku-5-5')).toBeVisible()
  await checkScreen(page, info, 'D8-admin-settings', 'demo-day')
})
