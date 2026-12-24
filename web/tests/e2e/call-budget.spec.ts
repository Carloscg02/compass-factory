import { expect, test } from "@playwright/test";
import completed from "../fixtures/api/task-completed.json" with { type: "json" };
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

for (const state of ["regular", "blocked", "absent"] as const) {
  test(`call budget: ${state}`, async ({ page }) => {
    const budget = state === "absent" ? null : {
      order_remaining: state === "blocked" ? 0 : 7,
      month_remaining: 24,
      uncertain: 2,
      pool: state === "blocked" ? "experiment" : "regular",
      reason: state === "blocked" ? "Saldo del encargo agotado" : null,
      resume: "Solicita una ampliación al operador.",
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
    if (budget) {
      expect(snapshot).toContain(`Encargo: ${budget.order_remaining} llamadas`);
      expect(snapshot).toContain("Mes: 24 llamadas");
      expect(snapshot).toContain("2 llamadas sin uso confirmado");
      expect(snapshot).toContain(state === "blocked" ? "Experimentos" : "Regular");
      expect(snapshot).toContain(budget.resume);
      if (budget.reason) expect(snapshot).toContain(budget.reason);
    } else {
      expect(snapshot).toContain("Saldo no disponible");
      expect(snapshot).not.toContain("Encargo:");
    }
  });
}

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
