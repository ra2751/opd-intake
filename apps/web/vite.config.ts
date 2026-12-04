/// <reference types="vitest/config" />
import { fileURLToPath, URL } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The kiosk calls the API on the same origin (/api). Locally Vite forwards /api to the API on
// port 8000 (`uv run python -m app.devserver`), or API_PORT, so no CORS is needed.
const apiPort = process.env.API_PORT ?? '8000'
const apiProxy = { '/api': { target: `http://127.0.0.1:${apiPort}`, changeOrigin: false } }

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: { proxy: apiProxy },
  preview: { proxy: apiProxy },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
