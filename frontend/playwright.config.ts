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
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] }, testIgnore: /responsive/ },
    { name: "mobile", use: { ...devices["Pixel 7"] }, testMatch: /responsive/ },
  ],
  webServer: [
    { command: "node e2e/stub-providers.mjs", port: 9911, reuseExistingServer: false },
    {
      command: "bash e2e/start-backend.sh",
      url: "http://localhost:8299/api/v1/health/live",
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
