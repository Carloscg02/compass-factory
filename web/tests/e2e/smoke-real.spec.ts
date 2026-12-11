import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";

const REPO_ROOT = path.resolve(process.cwd(), "..");
const FACTORY_BIN = path.join(REPO_ROOT, ".venv", "bin", "factory");
const DIST_DIR = path.resolve(process.cwd(), "dist");
const SMOKE_TOKEN = "kband-smoke-token-0123456789";

function allocateFreePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      if (!addr || typeof addr === "string") {
        server.close(() => reject(new Error("Could not allocate free port")));
        return;
      }
      const { port } = addr;
      server.close((err) => {
        if (err) reject(err);
        else resolve(port);
      });
    });
  });
}

async function waitForHealth(baseUrl: string, proc: ChildProcess, logs: string[]): Promise<void> {
  const deadline = Date.now() + 15_000;
  while (Date.now() < deadline) {
    if (proc.exitCode !== null) {
      throw new Error(
        `factory serve exited early with code ${proc.exitCode}.\nLogs:\n${logs.join("")}`,
      );
    }
    try {
      const res = await fetch(`${baseUrl}/api/health`);
      if (res.status === 200) {
        return;
      }
    } catch {
      // Server not listening yet
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Timed out waiting for ${baseUrl}/api/health.\nLogs:\n${logs.join("")}`);
}

async function stopProcess(proc: ChildProcess | undefined): Promise<void> {
  if (!proc || proc.exitCode !== null) return;
  await new Promise<void>((resolve) => {
    const timer = setTimeout(() => {
      try {
        proc.kill("SIGKILL");
      } catch {
        // Ignore already exited
      }
      resolve();
    }, 3_000);
    proc.once("exit", () => {
      clearTimeout(timer);
      resolve();
    });
    try {
      proc.kill("SIGTERM");
    } catch {
      clearTimeout(timer);
      resolve();
    }
  });
}

test.describe("Real factory serve smoke test", () => {
  let tmpDir = "";
  let baseUrl = "";
  let serverProc: ChildProcess | undefined;
  const serverLogs: string[] = [];

  test.beforeAll(async () => {
    expect(
      fs.existsSync(path.join(DIST_DIR, "index.html")),
      `Expected built SPA in ${DIST_DIR}`,
    ).toBe(true);

    const hasVenvFactory = fs.existsSync(FACTORY_BIN);
    const serverCmd = hasVenvFactory ? FACTORY_BIN : "python3";
    const serverArgsPrefix = hasVenvFactory
      ? []
      : ["-c", "from compass_factory.cli import app; app()"];
    const srcDir = path.join(REPO_ROOT, "src");
    const pythonPath = [srcDir, process.env.PYTHONPATH].filter(Boolean).join(path.delimiter);

    const port = await allocateFreePort();
    baseUrl = `http://127.0.0.1:${port}`;
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "kband-smoke-"));

    const repoDir = path.join(tmpDir, "repo");
    const stateDir = path.join(tmpDir, "state");
    const worktreesDir = path.join(tmpDir, "worktrees");
    fs.mkdirSync(repoDir, { recursive: true });
    fs.mkdirSync(stateDir, { recursive: true });
    fs.mkdirSync(worktreesDir, { recursive: true });

    execFileSync("git", ["init"], { cwd: repoDir, stdio: "ignore" });
    execFileSync("git", ["config", "user.name", "Smoke Test"], { cwd: repoDir, stdio: "ignore" });
    execFileSync("git", ["config", "user.email", "smoke@example.com"], {
      cwd: repoDir,
      stdio: "ignore",
    });
    fs.writeFileSync(path.join(repoDir, "README.md"), "# smoke repo\n", "utf8");
    execFileSync("git", ["add", "README.md"], { cwd: repoDir, stdio: "ignore" });
    execFileSync("git", ["commit", "-m", "init"], { cwd: repoDir, stdio: "ignore" });

    const cfgPath = path.join(tmpDir, "factory.yaml");
    const dbPath = path.join(stateDir, "factory.db");
    const eventsPath = path.join(stateDir, "events.jsonl");
    const liveLogsDir = path.join(stateDir, "live_logs");

    const yamlContent = [
      `worktree_base_dir: ${JSON.stringify(worktreesDir)}`,
      "web:",
      "  cookie_secure: false",
      `  events_path: ${JSON.stringify(eventsPath)}`,
      `  live_logs_dir: ${JSON.stringify(liveLogsDir)}`,
      "  repos:",
      `    demo: ${JSON.stringify(repoDir)}`,
      "",
    ].join("\n");
    fs.writeFileSync(cfgPath, yamlContent, "utf8");

    serverProc = spawn(
      serverCmd,
      [
        ...serverArgsPrefix,
        "serve",
        "--repo",
        repoDir,
        "--global-config",
        cfgPath,
        "--db",
        dbPath,
        "--host",
        "127.0.0.1",
        "--port",
        String(port),
        "--static-dir",
        DIST_DIR,
      ],
      {
        cwd: tmpDir,
        env: {
          ...process.env,
          ...(hasVenvFactory ? {} : { PYTHONPATH: pythonPath }),
          COMPASS_WEB_TOKEN: SMOKE_TOKEN,
        },
        stdio: ["ignore", "pipe", "pipe"],
      },
    );
    serverProc.stdout?.on("data", (chunk: Buffer) => serverLogs.push(chunk.toString("utf8")));
    serverProc.stderr?.on("data", (chunk: Buffer) => serverLogs.push(chunk.toString("utf8")));

    await waitForHealth(baseUrl, serverProc, serverLogs);
  });

  test.afterAll(async () => {
    await stopProcess(serverProc);
    if (tmpDir) {
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  });

  test("authenticates via HMAC cookie, renders Atención, supports /discovery deep-link, and preserves /api 404/405 JSON", async ({
    page,
  }) => {
    const loginGuard = attachConsoleGuard(page, { ignoreResourceStatuses: [401] });
    await page.goto(`${baseUrl}/`);

    await expect(page).toHaveURL(/\/login\?next=%2F$/);
    await expect(page.getByRole("heading", { level: 1, name: "Accede a kband" })).toBeVisible();
    await expectHealthyView(page, "smoke-real-login", loginGuard);

    const appGuard = attachConsoleGuard(page);
    await page.getByLabel("Token de acceso").fill(SMOKE_TOKEN);
    await page.getByRole("button", { name: "Entrar" }).click();

    await expect(page).toHaveURL(`${baseUrl}/`);
    await expect(page.getByRole("heading", { level: 1, name: "Atención" })).toBeVisible();
    await expect(page.getByText("Nada requiere tu atención")).toBeVisible();
    await expect(page.getByText("Sin tareas en ejecución")).toBeVisible();
    await expect(page.getByText("No hay tareas que coincidan")).toBeVisible();
    await expectHealthyView(page, "smoke-real-attention", appGuard);

    await page.goto(`${baseUrl}/discovery`);
    await expect(page.getByRole("heading", { level: 1, name: "Discovery" })).toBeVisible();
    await expect(page.getByText("Sin sesiones de Discovery")).toBeVisible();
    await expectHealthyView(page, "smoke-real-discovery", appGuard);

    const methodNotAllowedRes = await page.request.get(
      `${baseUrl}/api/tasks/nonexistent/approve`,
    );
    expect(methodNotAllowedRes.status()).toBe(405);
    expect(methodNotAllowedRes.headers()["allow"]).toBeTruthy();
    expect(await methodNotAllowedRes.json()).toEqual({ detail: expect.any(String) });

    const notFoundRes = await page.request.get(`${baseUrl}/api/nonexistent`);
    expect(notFoundRes.status()).toBe(404);
    expect(await notFoundRes.json()).toEqual({ detail: expect.any(String) });
  });
});
