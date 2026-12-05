import { defineConfig, devices } from '@playwright/test'

// Three kinds of browser test:
// - screens: every kiosk screen with a mocked API, at both sizes: screenshot, axe (WCAG 2.2 AA),
//   touch-target and overflow checks. No backend needed; runs in CI.
// - staff: every staff screen per role at laptop size with a mocked API, same checks; runs in CI.
// - walkthroughs: kiosk paths, and staff paths (override, doctor call in -> seen with feedback,
//   undo no-show, emergency acknowledge -> resolve), against the real local API (`E2E_API=1`),
//   which runs app.devserver on a fresh demo morning (--demo-day) with the scripted AI stand-in
//   (no cost) and the local sign-in stand-in. Local only.

const withApi = process.env.E2E_API === '1'
const apiPort = process.env.API_PORT ?? '8000' // the walkthroughs' API (and the preview's /api proxy)
const sizes = {
  kiosk: { width: 1080, height: 1920 },
  laptop: { width: 1366, height: 768 },
}

export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/clear-results.ts',
  outputDir: './test-results',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: { baseURL: 'http://127.0.0.1:4173', trace: 'off', ...devices['Desktop Chrome'] },
  projects: [
    ...Object.entries(sizes).map(([name, viewport]) => ({
      name: `screens-${name}`,
      testMatch: /screens\.spec\.ts/,
      use: { viewport, deviceScaleFactor: 1 },
    })),
    // Staff pages are used on a laptop (1366x768), the main size for the console.
    {
      name: 'screens-staff-laptop',
      testMatch: /staff\.spec\.ts/,
      use: { viewport: sizes.laptop, deviceScaleFactor: 1 },
    },
    // On the real API: first the staff screens on the fresh demo morning, then the walkthroughs.
    ...(withApi
      ? [
          {
            name: 'demo-day-staff-laptop',
            testMatch: /demo-day\.spec\.ts/,
            use: { viewport: sizes.laptop, deviceScaleFactor: 1 },
          },
        ]
      : []),
    ...(withApi
      ? Object.entries(sizes).map(([name, viewport]) => ({
          name: `walkthroughs-${name}`,
          testMatch: /(^|\/)walkthroughs\.spec\.ts/,
          dependencies: ['demo-day-staff-laptop'],
          use: { viewport, deviceScaleFactor: 1 },
        }))
      : []),
    ...(withApi
      ? [
          {
            name: 'walkthroughs-staff-laptop',
            testMatch: /staff-walkthroughs\.spec\.ts/,
            use: { viewport: sizes.laptop, deviceScaleFactor: 1 },
          },
        ]
      : []),
  ],
  webServer: [
    {
      command: 'npm run build && npx vite preview --host 127.0.0.1 --port 4173 --strictPort',
      url: 'http://127.0.0.1:4173',
      reuseExistingServer: true,
      timeout: 120_000,
    },
    ...(withApi
      ? [
          {
            command: `cd ../../services/api && uv run python -m app.devserver --local-sign-in --demo-day --port ${apiPort}`,
            url: `http://127.0.0.1:${apiPort}/health`,
            reuseExistingServer: true,
            timeout: 120_000,
          },
        ]
      : []),
  ],
})
