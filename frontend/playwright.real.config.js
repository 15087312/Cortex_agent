import { defineConfig } from '@playwright/test'

// 真实端到端：连真实后端(:8080)+真实 SQLite+真实 Chromium，零 mock。
// 前置：后端 `.venv311/bin/python main.py`，前端 `npx vite --host 127.0.0.1 --port 5173`。
export default defineConfig({
  testDir: './e2e-real',
  testMatch: '*.spec.js',
  timeout: 180_000,
  expect: { timeout: 30_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: 'http://127.0.0.1:5173',
    screenshot: 'always',
    trace: 'retain-on-failure',
    viewport: { width: 1440, height: 900 },
  },
})
