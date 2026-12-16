import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { expect, test } from "@playwright/test";
import { attachConsoleGuard, captureMobileEvidence, DIST_DIR, expectHealthyView } from "./helpers/agentEyes";

const REPO_ROOT = path.resolve(process.cwd(), "..");
const VENV_PYTHON = path.join(REPO_ROOT, ".venv", "bin", "python3");
const PYTHON = fs.existsSync(VENV_PYTHON) ? VENV_PYTHON : "python3";
const PYTHONPATH = [path.join(REPO_ROOT, "src"), process.env.PYTHONPATH].filter(Boolean).join(path.delimiter);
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
    const artifactsDir = path.join(stateDir, "artifacts");

    const yamlContent = [
      `worktree_base_dir: ${JSON.stringify(worktreesDir)}`,
      "artifacts:",
      `  root_dir: ${JSON.stringify(artifactsDir)}`,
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
      PYTHON,
      [
        "-c", "from compass_factory.cli import app; app()",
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
          PYTHONPATH,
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

  test("keeps each task's identity, lifecycle and acceptance result together", async ({ page }) => {
    execFileSync(PYTHON, [
      path.resolve("tests/fixtures/seed_receipts.py"),
      path.join(tmpDir, "state", "factory.db"),
      path.join(tmpDir, "repo"),
    ], { cwd: tmpDir, env: { ...process.env, PYTHONPATH } });
    const login = await page.request.post(`${baseUrl}/api/auth/login`, { data: { token: SMOKE_TOKEN } });
    expect(login.ok()).toBe(true);
    const guard = attachConsoleGuard(page);
    let verifiedScript: string | undefined;
    for (const task of [
      {
        id: "task-demo-import", title: "Importar tareas", status: "FAILED",
        state: "Fallida", result: "Incumple", criterion: "La importación conserva las fechas.",
      },
      {
        id: "task-demo-export", title: "Exportar tareas", status: "COMPLETED",
        state: "Completada", result: "Cumple", criterion: "El archivo contiene todas las tareas.",
      },
    ]) {
      const url = `${baseUrl}/tasks/${task.id}/evidence`;
      const [detail, script, document] = await Promise.all([
        page.waitForResponse(`${baseUrl}/api/tasks/${task.id}`),
        page.waitForResponse(`${baseUrl}/assets/*.js`),
        page.goto(url),
      ]);
      const index = fs.readFileSync(path.join(DIST_DIR, "index.html"));
      expect((await document?.body())?.equals(index), "Unexpected SPA entry point").toBe(true);
      if (script.status() === 304) {
        expect(script.url()).toBe(verifiedScript);
      } else {
        expect(script.status()).toBe(200);
        const bundle = path.basename(new URL(script.url()).pathname);
        const javascript = fs.readFileSync(path.join(DIST_DIR, "assets", bundle));
        expect((await script.body()).equals(javascript), "Unexpected JavaScript bundle").toBe(true);
        verifiedScript = script.url();
      }
      expect(detail.status()).toBe(200);
      expect((await detail.json()).task).toMatchObject({ task_id: task.id, status: task.status });
      await expect(page).toHaveURL(url);
      await expect(page.getByRole("heading", { level: 1, name: task.title, exact: true })).toBeVisible();
      await expect(page.getByText(task.state, { exact: true })).toBeVisible();
      const receipt = page.getByRole("region").filter({
        has: page.getByText(task.criterion, { exact: true }),
      });
      await expect(receipt.locator("header").getByText(task.result, { exact: true })).toBeVisible();
      const row = receipt.getByRole("listitem");
      await expect(row).toHaveCount(1);
      await expect(row.getByText(task.criterion, { exact: true })).toBeInViewport({ ratio: 1 });
      await expect(row.getByText(task.result, { exact: true })).toBeVisible();
      const opposite = task.result === "Cumple" ? "Incumple" : "Cumple";
      await expect(receipt.getByText(opposite, { exact: true })).toHaveCount(0);
      if (task.id === "task-demo-export") {
        const baseRed = page.getByRole("region", { name: "Base-Red" });
        await expect(baseRed).toBeVisible();
        await expect(baseRed.getByText("Falla en base · pasa en candidato", { exact: true })).toBeVisible();
        await expect(baseRed.getByText("tests/test_export.py", { exact: true })).toBeVisible();
      } else {
        await expect(page.getByRole("region", { name: "Base-Red" })).toHaveCount(0);
      }
      await expectHealthyView(page, task.id, guard);
    }
    await captureMobileEvidence(page, "recibo-movil");
    await page.getByRole("region", { name: "Base-Red" }).scrollIntoViewIfNeeded();
    await captureMobileEvidence(page, "base-red-movil");
  });

  test("renders FAILED recovery diagnostics, distinguishes backlog vs task status, and captures mobile retry view", async ({
    page,
  }) => {
    execFileSync(PYTHON, [
      path.resolve("tests/fixtures/seed_receipts.py"),
      path.join(tmpDir, "state", "factory.db"),
      path.join(tmpDir, "repo"),
    ], { cwd: tmpDir, env: { ...process.env, PYTHONPATH } });
    const login = await page.request.post(`${baseUrl}/api/auth/login`, { data: { token: SMOKE_TOKEN } });
    expect(login.ok()).toBe(true);
    const guard = attachConsoleGuard(page);

    await page.goto(`${baseUrl}/backlog/bl-demo-retry`);
    const detail = page.getByRole("article", { name: "Recuperar flujo fallido" });
    await expect(detail.getByText("En cola", { exact: true })).toBeVisible();
    await expect(detail.getByText("Tarea: Fallida", { exact: true })).toBeVisible();
    await expectHealthyView(page, "retry-backlog-detail", guard);

    await page.goto(`${baseUrl}/tasks/task-demo-retry/thread`);
    const recovery = page.getByRole("region", { name: "Recuperación" });
    await expect(recovery).toBeVisible();
    await expect(recovery.getByText("Fallo en code_audit", { exact: true })).toBeVisible();
    await expectHealthyView(page, "retry-thread-detail", guard);

    await recovery.getByRole("button", { name: "Reintentar tarea" }).click();
    const dialog = page.getByRole("dialog", { name: /Recuperar y reintentar tarea/i });
    await expect(dialog).toBeVisible();
    await captureMobileEvidence(page, "retry-movil");
    await dialog.getByRole("button", { name: "Confirmar reintento" }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText("En cola", { exact: true })).toBeVisible();
  });

  test("renders real risk_gate approval_summary, valid capture, and intelligible EvidenceTab from factory serve", async ({
    page,
  }) => {
    execFileSync(PYTHON, [
      path.resolve("tests/fixtures/seed_receipts.py"),
      path.join(tmpDir, "state", "factory.db"),
      path.join(tmpDir, "repo"),
    ], { cwd: tmpDir, env: { ...process.env, PYTHONPATH } });
    const login = await page.request.post(`${baseUrl}/api/auth/login`, { data: { token: SMOKE_TOKEN } });
    expect(login.ok()).toBe(true);
    const guard = attachConsoleGuard(page);

    await page.goto(`${baseUrl}/`);
    const card = page.getByRole("article", {
      name: "Aprobación pendiente: Aprobación comprensible en kband",
    });
    await expect(card.getByText(/Añade resumen ejecutivo de aprobación/)).toBeVisible();
    await expect(card.getByText("Riesgo alto · requiere revisión humana")).toBeVisible();
    await expect(card.getByText("2/2 comprobaciones superadas")).toBeVisible();
    await expect(card.getByText("Candidato aprobado por el Auditor")).toBeVisible();
    await expect(card.getByRole("button", { name: "Ampliar aprobacion-movil.png" })).toBeVisible();
    await expect(card.locator(".bg-accent-primary")).toHaveCount(1);
    await expect(card.getByRole("button", { name: "Aprobar y mergear" })).toHaveClass(/bg-accent-primary/);
    await expectHealthyView(page, "smoke-real-risk-gate", guard);

    await page.goto(`${baseUrl}/tasks/task-demo-risk-gate/evidence`);
    const riskRegion = page.getByRole("region", { name: "Riesgo de entrega" });
    await expect(riskRegion.getByText("Riesgo alto · requiere revisión humana")).toBeVisible();
    await expect(riskRegion.getByText(/460 líneas/)).toBeVisible();
    const receiptRegion = page.getByRole("region", { name: "Recibo de verificación" });
    await expect(receiptRegion.getByText("Posible manipulación de tests detectada")).toBeVisible();
    await expect(receiptRegion.getByText("Candidato aprobado por el Auditor")).toBeVisible();
    const baseRedRegion = page.getByRole("region", { name: "Base-Red" });
    await expect(baseRedRegion.getByText("No concluyente")).toBeVisible();
    await expect(baseRedRegion.getByText(/módulo ausente en la base/i)).toBeVisible();
    await expectHealthyView(page, "smoke-real-risk-evidence", guard);
  });
});
