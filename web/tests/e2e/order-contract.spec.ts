import { expect, test, type Page } from "@playwright/test";
import completed from "../fixtures/api/task-completed.json" with { type: "json" };
import { attachConsoleGuard, captureMobileEvidence, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

const item = {
  item_id: "bl-order", repo_alias: "alpha", repo_path: "/tmp/repo-alpha", parent_id: null,
  kind: "feature", title: "Guardar el valor", summary: "", details_md: "", priority: "P1",
  status: "OPEN", position: 0, discovery_session_id: null, task_id: null, source_key: "guardar",
  created_at: "2026-12-12T10:00:00Z", updated_at: "2026-12-12T10:00:00Z",
  task_status: null, discovery_status: null,
};

async function openLaunch(page: Page, contract: object) {
  await mockApi(page, {
    "GET /api/backlog": { body: { items: [item] } },
    "GET /api/backlog/bl-order": { body: { item, children: [], contract } },
  });
  await page.goto("/backlog/bl-order");
  await page.getByRole("button", { name: "Lanzar a fábrica" }).first().click();
  return page.getByRole("dialog").getByRole("region", { name: "Contrato del encargo" });
}

test("launching explains what is missing and which decision will stop the task", async ({ page }) => {
  const guard = attachConsoleGuard(page);
  const gaps = [
    "Faltan las superficies permitidas.",
    "Superficie no válida: src/una/ruta/muy/larga/que/no/cabe/en/una/pantalla/estrecha/**/*.ts",
  ];
  const contract = await openLaunch(page, {
    confirmed: false, gaps, open_decisions: ["¿Se guarda el historial?"],
  });
  await expect(contract.getByText("Trabajo asistido")).toBeVisible();
  for (const text of [...gaps, "¿Se guarda el historial?"]) {
    await expect(contract.getByText(text)).toBeVisible();
  }
  await expect(page.getByRole("button", { name: "Confirmar y lanzar" })).toBeEnabled();
  await captureMobileEvidence(page, "order-contract-gaps");
  await expectHealthyView(page, "order-contract-gaps", guard);
});

test("a complete contract says so in one line", async ({ page }) => {
  const guard = attachConsoleGuard(page);
  const contract = await openLaunch(page, { confirmed: true, gaps: [], open_decisions: [] });
  await expect(contract.getByText("Contrato completo")).toBeVisible();
  await expect(contract.getByRole("listitem")).toHaveCount(0);
  await expectHealthyView(page, "order-contract-complete", guard);
});

test("a task shows how its item changed after launch", async ({ page }) => {
  const id = completed.task.task_id;
  await mockApi(page, {
    [`GET /api/tasks/${id}`]: {
      body: { ...completed, order_change: "-- usar un entero\n+- usar texto" },
    },
  });
  const guard = attachConsoleGuard(page);
  await page.goto(`/tasks/${id}/thread`);
  await expect(page.getByText("usar texto")).toBeVisible();
  await expect(page.getByText(/sigue con el texto que se congeló/)).toBeVisible();
  await expectHealthyView(page, "order-contract-change", guard);
});
