import { expect, type Page, type TestInfo } from '@playwright/test'
import { appendFileSync, mkdirSync } from 'node:fs'
import { join } from 'node:path'

import { OUT } from './helpers'

// Kiosk steps shared by the walkthroughs (real local API).

export const NONE = 'None of these'
export const NOT_SURE = 'I am not sure about one of these'

/** Records each kiosk API step (path, status, step type) so the evidence shows the real flow. */
export function recordSteps(page: Page, info: TestInfo, name: string): () => void {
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

/** `start` is the kiosk's start URL, e.g. "/?kiosk=kiosk-2" for the second kiosk. */
export async function checkIn(page: Page, phone: string, start = '/') {
  await page.goto(start)
  await page.getByRole('button', { name: 'Start' }).click()
  await page.getByLabel('Mobile number').fill(phone)
  await page.getByRole('button', { name: 'Send code' }).click()
  await page.getByLabel('Code sent to your mobile').fill('123456')
  await page.getByRole('button', { name: 'Continue' }).click()
}

export async function consentAndComplain(page: Page, area: string, text: string) {
  await page.getByRole('button', { name: 'I agree' }).click()
  await page.getByRole('radio', { name: area }).click()
  await page.getByLabel('Tell us in your own words').fill(text)
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect(page.getByRole('checkbox', { name: NONE })).toBeVisible()
}

export async function tick(page: Page, ...signs: string[]) {
  for (const s of signs) await page.getByRole('checkbox', { name: s }).click()
  await page.getByRole('button', { name: 'Continue' }).click()
}

/** Answers bank questions ("No" when offered, else the first option) until the summary shows.
 *  Waits for each question number in turn (the checklist was Question 1), so it never taps a
 *  screen that is still under the loading overlay. */
export async function answerUntilSummary(page: Page) {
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

export async function expectBooked(page: Page) {
  await expect(page.getByRole('heading', { name: 'You are checked in' })).toBeVisible()
  await expect(page.getByText(/^[A-Z]{2}-\d+$/)).toBeVisible() // token, e.g. OR-336
  await expect(page.getByRole('img', { name: /QR code for token/ })).toBeVisible()
}
