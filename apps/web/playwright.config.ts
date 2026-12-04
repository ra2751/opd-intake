import { defineConfig, devices } from '@playwright/test'

// Two kinds of browser test:
// - screens: every kiosk screen with a mocked API, at both sizes: screenshot, axe (WCAG 2.2 AA),
//   touch-target and overflow checks. No backend needed; runs in CI.
// - walkthroughs: five end-to-end paths against the real local API (`E2E_API=1`), which runs
//   app.devserver with the scripted AI stand-in (no cost). Local only.

const withApi = process.env.E2E_API === '1'
const sizes = {
  kiosk: { width: 1080, height: 1920 },
  laptop: { width: 1366, height: 768 },
}

export default defineConfig({
  testDir: './e2e',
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
    ...(withApi
      ? Object.entries(sizes).map(([name, viewport]) => ({
          name: `walkthroughs-${name}`,
          testMatch: /walkthroughs\.spec\.ts/,
          use: { viewport, deviceScaleFactor: 1 },
        }))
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
            command: 'cd ../../services/api && uv run python -m app.devserver',
            url: 'http://127.0.0.1:8000/health',
            reuseExistingServer: true,
            timeout: 120_000,
          },
        ]
      : []),
  ],
})
