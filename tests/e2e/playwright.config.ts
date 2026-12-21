import { defineConfig } from "@playwright/test";

const env = { BACKEND_PORT: "8100", FRONTEND_PORT: "3100", HOST: "127.0.0.1" };
const baseURL = `http://127.0.0.1:${env.FRONTEND_PORT}`;

export default defineConfig({
  testDir: ".",
  // One SQLite file is shared by all tests, so they run in order.
  workers: 1,
  forbidOnly: !!process.env.CI,
  reporter: "list",
  use: { baseURL, trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [
    { name: "first-run", testMatch: "first-run.spec.ts", use: { viewport: { width: 1440, height: 900 } } },
    {
      name: "desktop",
      testMatch: "foundation.spec.ts",
      dependencies: ["first-run"],
      use: { viewport: { width: 1440, height: 900 } },
    },
    {
      name: "phone",
      testMatch: "foundation.spec.ts",
      dependencies: ["first-run"],
      use: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 },
    },
  ],
  webServer: [
    {
      command: "node serve.mjs backend",
      url: `http://127.0.0.1:${env.BACKEND_PORT}/api/v1/health`,
      env,
      timeout: 60_000,
    },
    { command: "node serve.mjs frontend", url: baseURL, env, timeout: 120_000 },
  ],
});
