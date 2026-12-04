import AxeBuilder from '@axe-core/playwright'
import { expect, type Page, type TestInfo } from '@playwright/test'
import { appendFileSync, mkdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const OUT = join(dirname(fileURLToPath(import.meta.url)), '..', 'e2e-output')
const WCAG = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']

function size(info: TestInfo): string {
  return info.project.name.split('-').pop() ?? 'unknown'
}

/** Screenshot, axe scan (WCAG 2.2 AA), touch targets >= 48 px, no sideways scrolling. */
export async function checkScreen(page: Page, info: TestInfo, name: string, kind = 'screens') {
  await page.waitForTimeout(150) // let focus and fonts settle
  const dir = join(OUT, kind, size(info))
  mkdirSync(dir, { recursive: true })
  await page.screenshot({ path: join(dir, `${name}.png`), fullPage: true })

  const axe = await new AxeBuilder({ page }).withTags(WCAG).analyze()
  const violations = axe.violations.map((v) => ({
    id: v.id,
    impact: v.impact,
    nodes: v.nodes.map((n) => n.target.join(' ')).slice(0, 5),
  }))
  mkdirSync(OUT, { recursive: true })
  appendFileSync(
    join(OUT, `a11y-${kind}.jsonl`),
    JSON.stringify({ size: size(info), screen: name, passes: axe.passes.length, violations }) + '\n',
  )
  expect(violations, `axe violations on ${name}`).toEqual([])

  const small = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>('button, input, textarea, [role="checkbox"], [role="radio"]')]
      .filter((el) => el.offsetParent !== null)
      .map((el) => ({ el, box: el.getBoundingClientRect() }))
      .filter(({ box }) => box.height < 48 || box.width < 48)
      .map(({ el, box }) => `${el.tagName} "${el.textContent?.trim().slice(0, 30)}" ${box.width}x${box.height}`),
  )
  expect(small, `touch targets under 48 px on ${name}`).toEqual([])

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  expect(overflow, `sideways scrolling on ${name}`).toBeLessThanOrEqual(0)
}

/** Nothing about the patient in the URL or browser storage. */
export async function expectNoPatientDataStored(page: Page) {
  const stored = await page.evaluate(() => ({
    local: window.localStorage.length,
    session: window.sessionStorage.length,
    cookies: document.cookie,
    url: window.location.href,
  }))
  expect(stored.local).toBe(0)
  expect(stored.session).toBe(0)
  expect(stored.cookies).toBe('')
  expect(new URL(stored.url).pathname).toBe('/')
  expect(new URL(stored.url).search).toBe('')
}
