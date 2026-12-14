import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { test as base } from "@playwright/test";

export const backend = path.resolve(import.meta.dirname, "../../../backend");
export { expect } from "@playwright/test";

// The workflows change transactions and restore backups. Always run against
// a separate ledger and an OS-assigned port, even for standalone invocations.
export const test = base.extend({
  baseURL: async ({ browserName }, provideUrl) => {
    const directory = await mkdtemp(path.join(tmpdir(), `expense-e2e-${browserName}-`));
    const server = spawn(
      path.join(backend, ".venv/bin/python"),
      ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "0", "--no-access-log"],
      { cwd: backend, env: { ...process.env, FINANCE_DATA_DIR: directory } },
    );
    try {
      const url = await new Promise<string>((resolve, reject) => {
        let startup = "";
        server.once("error", reject);
        server.once("exit", () => reject(new Error(startup || "Isolated application exited")));
        server.stderr.on("data", (data: Buffer) => {
          startup += data.toString();
          const address = startup.match(/http:\/\/127\.0\.0\.1:\d+\b/);
          if (address) resolve(address[0]);
        });
      });
      await provideUrl(url);
    } finally {
      if (server.pid && server.exitCode === null && server.signalCode === null) {
        const stopped = once(server, "exit");
        server.kill("SIGTERM");
        await stopped;
      }
      await rm(directory, { recursive: true, force: true });
    }
  },
});
