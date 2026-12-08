import { defineConfig } from "@playwright/test";

// Override both if a server from an earlier run is still holding the defaults: Playwright reuses a server it
// finds on the port, which can be running stale code.
const API_PORT = Number(process.env.E2E_API_PORT ?? 8765);
const WEB_PORT = Number(process.env.E2E_WEB_PORT ?? 3100);

/**
 * E2E runs the real stack end to end: the production Next.js build in front of the real
 * FastAPI app, with only the LLM / search / fetch replaced by scripted fakes (no network, no cost).
 */
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1, // one shared backend, and runs are stateful
  retries: process.env.CI ? 1 : 0,
  timeout: 60_000,
  expect: { timeout: 20_000 },
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: `http://127.0.0.1:${WEB_PORT}`,
    trace: "retain-on-failure",
    // Behind a proxy that blocks browser downloads? PLAYWRIGHT_CHANNEL=chrome uses installed Chrome.
    channel: process.env.PLAYWRIGHT_CHANNEL,
  },
  webServer: [
    {
      command: `uv run python -m tests.e2e_server --port ${API_PORT}`,
      cwd: "../backend",
      url: `http://127.0.0.1:${API_PORT}/healthz`,
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
    {
      command: `npm run build && npx next start --port ${WEB_PORT} --hostname 127.0.0.1`,
      url: `http://127.0.0.1:${WEB_PORT}/login`,
      env: { BACKEND_URL: `http://127.0.0.1:${API_PORT}` },
      reuseExistingServer: !process.env.CI,
      timeout: 240_000,
    },
  ],
});
