import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 45_000,
  expect: {
    timeout: 10_000,
  },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:13000",
    trace: "retain-on-failure",
    headless: true,
  },
  webServer: [
    {
      command: ".venv/bin/python scripts/run_e2e_backend.py",
      cwd: "..",
      url: "http://127.0.0.1:18000/health/db",
      reuseExistingServer: false,
      timeout: 30_000,
    },
    {
      command: "BACKEND_URL=http://127.0.0.1:18000 npm run build && BACKEND_URL=http://127.0.0.1:18000 npx next start -H 127.0.0.1 -p 13000",
      url: "http://127.0.0.1:13000/login",
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
