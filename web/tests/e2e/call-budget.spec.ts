import { expect, test } from "@playwright/test";
import completed from "../fixtures/api/task-completed.json" with { type: "json" };
import { makeDiagnostics, makePause } from "../fixtures/retryDiagnostics";
import { attachConsoleGuard, captureMobileEvidence, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

for (const state of ["regular", "blocked", "absent"] as const) {
  test(`call budget: ${state}`, async ({ page }) => {
    const budget = state === "absent" ? null : {
      used: state === "blocked" ? 8 : 3,
      limit: 10,
      remaining: state === "blocked" ? 2 : 7,
      order_remaining: state === "blocked" ? 2 : 7,
      uncertain: 2,
      reason: state === "blocked" ? "Presupuesto de llamadas de la tarea agotado: límite alcanzado." : null,
      resume: "Continúa desde la web con 5 más o déjala aquí.",
    };
    await mockApi(page, {
      [`GET /api/tasks/${completed.task.task_id}`]: {
        body: { ...completed, call_budget: budget },
      },
    });
    const guard = attachConsoleGuard(page);
    await page.goto(`/tasks/${completed.task.task_id}/thread`);
    await expect(page.getByRole("heading", { name: "Presupuesto de llamadas" })).toBeVisible();
    const snapshot = await expectHealthyView(page, `call-budget-${state}`, guard);
    expect(snapshot).toContain("Presupuesto de llamadas");
    expect(snapshot).not.toContain("Mes:");
    expect(snapshot).not.toContain("Experimentos");
    expect(snapshot).not.toContain("Bolsa");
    if (budget) {
      expect(snapshot).toContain(`Usadas: ${budget.used} de ${budget.limit} llamadas`);
      expect(snapshot).toContain(`Faltan: ${budget.remaining} llamadas`);
      expect(snapshot).toContain("2 llamadas sin uso confirmado");
      expect(snapshot).toContain(budget.resume);
      if (budget.reason) expect(snapshot).toContain(budget.reason);
      if (state === "blocked") await captureMobileEvidence(page, "call-budget");
    } else {
      expect(snapshot).toContain("Saldo no disponible");
      expect(snapshot).not.toContain("Usadas:");
    }
  });
}

test("a call-budget pause uses the unified screen and offers five more calls", async ({ page }) => {
  const id = completed.task.task_id;
  const pause = makePause({
    kind: "call_budget",
    stage: "build",
    reasons: ["balance"],
    explanation: "Se agotó el límite de llamadas de la tarea.",
    rejections: 0,
    limit: 0,
    calls_used: 10,
    calls_limit: 10,
    calls_remaining: 0,
    calls_left: 0,
    options: [
      { id: "continue", label: "Continuar con 5 más", description: "Añade 5 llamadas y reanuda desde la etapa pendiente." },
      { id: "park", label: "Dejarla aquí", description: "Conserva el trabajo y deja la tarea en pausa." },
    ],
  });
  const diagnostics = makeDiagnostics({ task_id: id, pause });
  await mockApi(page, {
    [`GET /api/tasks/${id}`]: {
      body: {
        ...completed,
        task: { ...completed.task, status: "FAILED", current_stage: "build" },
        call_budget: {
          used: 10,
          limit: 10,
          remaining: 0,
          order_remaining: 0,
          uncertain: 0,
          reason: "Presupuesto de llamadas de la tarea agotado: límite alcanzado.",
          resume: "Continúa desde la web con 5 más o déjala aquí.",
        },
        retry_diagnostics: diagnostics,
      },
    },
    [`GET /api/tasks/${id}/retry-plan`]: { body: diagnostics },
  });
  const guard = attachConsoleGuard(page);
  await page.goto(`/tasks/${id}/thread`);
  const recovery = page.getByRole("region", { name: "Recuperación" });
  await expect(recovery.getByText("En pausa en build")).toBeVisible();
  await expect(recovery.getByRole("button", { name: "Continuar con 5 más" })).toBeEnabled();
  await expect(recovery.getByRole("button", { name: "Dejarla aquí" })).toBeVisible();
  await expect(page.getByLabel("Correcciones permitidas")).toHaveCount(0);
  await recovery.scrollIntoViewIfNeeded();
  await expectHealthyView(page, "call-budget-pause", guard);
  await captureMobileEvidence(page, "call-budget-pause");
});

test("call budget: never shows a balance during loading or a failed fetch", async ({ page }) => {
  const key = `GET /api/tasks/${completed.task.task_id}`;
  let release!: () => void;
  const waiting = new Promise<void>((resolve) => { release = resolve; });
  const api = await mockApi(page, {
    [key]: async () => {
      await waiting;
      return { status: 500, body: { detail: "No disponible" } };
    },
  });
  const section = page.getByRole("heading", { name: "Presupuesto de llamadas" });
  await page.goto(`/tasks/${completed.task.task_id}/thread`, { waitUntil: "domcontentloaded" });
  try {
    await expect(page.getByRole("status", { name: "Cargando detalle de tarea" })).toBeVisible();
    await expect(section).toHaveCount(0);
  } finally {
    release();
  }
  await expect(page.getByText("No se pudo cargar la tarea")).toBeVisible();
  await expect(section).toHaveCount(0);
  api.setOverride(key, { body: { ...completed, call_budget: null } });
  await page.getByRole("button", { name: "Reintentar" }).click();
  await expect(page.getByText("Saldo no disponible")).toBeVisible();
});
