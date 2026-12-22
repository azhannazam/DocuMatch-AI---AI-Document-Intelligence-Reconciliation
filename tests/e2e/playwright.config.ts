import { defineConfig } from "@playwright/test";

const env = { BACKEND_PORT: "8100", FRONTEND_PORT: "3100", HOST: "127.0.0.1",
  FAKE_OLLAMA_PORT: "8199",
  OLLAMA_BASE_URL: "http://127.0.0.1:8199",
  OLLAMA_MODEL: "fake:1b",
  OCR_PRIMARY: "tesseract",
};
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
      testMatch: [
        "foundation.spec.ts", "processing.spec.ts", "reconciliation.spec.ts", "reporting.spec.ts", "own-host.spec.ts",
      ],
      dependencies: ["first-run"],
      use: { viewport: { width: 1440, height: 900 } },
    },
    {
      name: "phone",
      testMatch: ["foundation.spec.ts", "processing.spec.ts", "reconciliation.spec.ts", "reporting.spec.ts"],
      dependencies: ["first-run"],
      use: { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 },
    },
    // The narrowest and the widest phones the spec names. Every page, and the core flow at 360 px.
    // Last, so that the evaluation run that the tour stores does not change what the tests above see.
    {
      name: "phone-360",
      testMatch: ["phone-tour.spec.ts", "phone-flow.spec.ts"],
      dependencies: ["first-run"],
      use: { viewport: { width: 360, height: 740 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 },
    },
    {
      name: "phone-430",
      testMatch: ["phone-tour.spec.ts"],
      dependencies: ["first-run"],
      use: { viewport: { width: 430, height: 932 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 },
    },
  ],
  webServer: [
    { command: "node fake-ollama.mjs", url: "http://127.0.0.1:8199/api/tags", env },
    {
      command: "node serve.mjs backend",
      url: `http://127.0.0.1:${env.BACKEND_PORT}/api/v1/health`,
      env,
      timeout: 60_000,
    },
    { command: "node serve.mjs frontend", url: baseURL, env, timeout: 120_000 },
  ],
});
