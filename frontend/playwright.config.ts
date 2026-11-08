import { defineConfig, devices } from "@playwright/test";

const executablePath = process.env.PLAYWRIGHT_CHROMIUM_PATH || undefined;

export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  fullyParallel: false,
  timeout: 30_000,
  reporter: [["list"]],
  use: {
    baseURL: "http://localhost:8299",
    trace: "retain-on-failure",
    launchOptions: { executablePath },
  },
  // The specs share one backend. The first-run checks need an empty library, so they
  // run before anything adds titles.
  projects: [
    { name: "first-run", use: { ...devices["Desktop Chrome"] }, testMatch: /smoke/ },
    {
      name: "desktop",
      use: { ...devices["Desktop Chrome"] },
      testIgnore: /smoke|responsive/,
      dependencies: ["first-run"],
    },
    {
      name: "mobile",
      use: { ...devices["Pixel 7"] },
      testMatch: /responsive/,
      dependencies: ["desktop"],
    },
  ],
  webServer: [
    { command: "node e2e/stub-providers.mjs", port: 9911, reuseExistingServer: false },
    {
      command: "cd ../backend && uv run python ../frontend/e2e/web-seed.py",
      port: 9913,
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: "bash e2e/start-backend.sh",
      url: "http://localhost:8299/api/v1/health/live",
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: "bash e2e/start-backend-lan.sh",
      url: "http://127.0.0.1:8298/api/v1/health/live",
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
