import { defineConfig, devices } from "@playwright/test";

const API = process.env.API_INTERNAL_URL ?? "http://127.0.0.1:8000";
const WEB = process.env.E2E_BASE_URL ?? "http://127.0.0.1:3000";

export default defineConfig({
  testDir: "./e2e/tests",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: WEB,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "off",
  },
  projects: [
    { name: "phone", use: { ...devices["Pixel 7"] } },
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
  ],
  webServer: process.env.E2E_NO_SERVER
    ? undefined
    : [
        {
          command: "bash -c 'cd backend && python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000'",
          url: `${API}/api/v1/healthz`,
          reuseExistingServer: !process.env.CI,
          timeout: 120_000,
        },
        {
          command: "npm run dev -- --port 3000",
          url: `${WEB}/login`,
          reuseExistingServer: !process.env.CI,
          timeout: 120_000,
        },
      ],
});
