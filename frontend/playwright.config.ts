import fs from "node:fs";
import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/e2e",
  timeout: 45_000,
  fullyParallel: false,
  retries: 0,
  use: {
    actionTimeout: 6000,
    headless: true,
    channel: fs.existsSync("/Applications/Google Chrome.app") ? "chrome" : undefined,
    viewport: { width: 1360, height: 900 },
  },
});
