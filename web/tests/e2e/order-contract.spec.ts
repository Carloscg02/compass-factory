import { expect, test, type Page } from "@playwright/test";
import adr from "../fixtures/api/task-adr.json" with { type: "json" };
import session from "../fixtures/api/discovery-session.json" with { type: "json" };
import completed from "../fixtures/api/task-completed.json" with { type: "json" };
import contract from "../fixtures/api/contract-preview.json" with { type: "json" };
import { attachConsoleGuard, captureMobileEvidence, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

const item = {
  item_id: "bl-order", repo_alias: "alpha", repo_path: "/tmp/repo-alpha", parent_id: null,
  kind: "feature", title: "Guardar el valor", summary: "", details_md: "", priority: "P1",
  status: "OPEN", position: 0, discovery_session_id: null, task_id: null, source_key: "guardar",
  created_at: "2026-12-12T10:00:00Z", updated_at: "2026-12-12T10:00:00Z",
  task_status: null, discovery_status: null,
};

async function openLaunch(page: Page, preview: object = {}) {
  const controller = await mockApi(page, {
    "GET /api/backlog": { body: { items: [item] } },
    "GET /api/backlog/bl-order": { body: { item, children: [] } },
    "POST /api/contracts/preview": (req) => {
      const { terms } = req.bodyJson as { terms?: object };
      const edited = terms ? { terms, digest: "d2", gaps: [], errors: [] } : {};
      return { body: { ...contract, ...preview, ...edited } };
    },
    "POST /api/backlog/bl-order/launch": {
      body: { item: { ...item, task_id: completed.task.task_id }, task: completed.task },
    },
  });
  await page.goto("/backlog/bl-order");
  await page.getByRole("button", { name: "Lanzar a fábrica" }).first().click();
  const view = page.getByRole("dialog").getByRole("region", { name: "Contrato del encargo" });
  const launched = () =>
    controller.requests.find((r) => r.pathname.endsWith("/launch"))?.bodyJson as
      | { contract: object }
      | undefined;
  return { view, launched };
}

for (const colorScheme of ["light", "dark"] as const) {
  test(`a complete contract is launched in one action (${colorScheme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    const guard = attachConsoleGuard(page);
    const { view, launched } = await openLaunch(page);
    await expect(view.getByText("Listo para lanzar")).toBeVisible();
    await expect(view.getByText(contract.terms.resultado)).toBeVisible();
    await expect(view.getByText("src/metrics/")).toHaveCount(0);
    await captureMobileEvidence(page, `order-contract-ready-${colorScheme}`);
    await expectHealthyView(page, `order-contract-ready-${colorScheme}`, guard);
    await page.getByRole("button", { name: "Lanzar", exact: true }).click();
    await expect.poll(() => launched()?.contract).toEqual({
      terms: contract.terms, digest: "d1", source_rev: "r1", confirm: true,
    });
  });
}

test("an unusable path stops the launch until it is corrected", async ({ page }) => {
  const guard = attachConsoleGuard(page);
  const question = "¿Se guarda el historial?";
  const { view, launched } = await openLaunch(page, {
    terms: { ...contract.terms, decisiones: [{ pregunta: question, respuesta: "" }] },
    gaps: [`Falta decidir: ${question}`],
    errors: [
      "La ruta «src/una/ruta/muy/larga/que/no/cabe/en/una/pantalla/estrecha/**/*.ts» tiene que ser un archivo o una carpeta concretos.",
    ],
    notes: ["Discovery amplía el alcance de la ficha: deploy/."],
  });
  const confirm = page.getByRole("button", { name: "Lanzar", exact: true });
  await expect(confirm).toBeDisabled();
  await expect(confirm).toBeInViewport({ ratio: 1 });
  await captureMobileEvidence(page, "order-contract-gaps");
  await expectHealthyView(page, "order-contract-gaps", guard);
  await view.getByLabel(question).fill("No");
  await confirm.click();
  await expect.poll(() => launched()?.contract).toMatchObject({
    terms: { decisiones: [{ pregunta: question, respuesta: "No" }] }, digest: "d2", confirm: true,
  });
});

test("a plain idea is launched without filling anything in", async ({ page }) => {
  const guard = attachConsoleGuard(page);
  const terms = {
    ...contract.terms, resultado: "", criterios: [], decisiones: [],
    alcance: { permitir: [], prohibir: [] },
  };
  const { view, launched } = await openLaunch(page, {
    terms, automatic_merge: true, gaps: ["Falta al menos un criterio esencial."],
  });
  await expect(view.getByText(/La fábrica completa lo que falta/)).toBeVisible();
  await captureMobileEvidence(page, "order-contract-idea");
  await expectHealthyView(page, "order-contract-idea", guard);
  await page.getByRole("button", { name: "Lanzar", exact: true }).click();
  await expect.poll(() => launched()?.contract).toMatchObject({ terms, confirm: false });
});

test("technical details can be unfolded and edited", async ({ page }) => {
  const guard = attachConsoleGuard(page);
  const { view } = await openLaunch(page, { automatic_merge: true });
  await view.getByRole("button", { name: "Ver y editar los detalles" }).click();
  await expect(view.getByLabel("Rutas prohibidas")).toHaveValue("src/metrics/secrets.py");
  await view.getByRole("button", { name: "Añadir criterio" }).click();
  await expect(view.getByLabel("Identificador del criterio 2")).toHaveValue("CA-2");
  await captureMobileEvidence(page, "order-contract-details");
  await expect(page.getByRole("button", { name: "Lanzar sin fusión automática" })).toBeInViewport({ ratio: 1 });
  await expectHealthyView(page, "order-contract-details", guard);
});

test("an open decision is answered in words before the build", async ({ page }) => {
  const id = adr.task.task_id;
  const pending = {
    summary: "Falta decidir antes de implementar:\n- ¿Se guarda el historial?",
    affected_adrs: [], options: [], raw_block: "",
  };
  const controller = await mockApi(page, {
    [`GET /api/tasks/${id}`]: {
      body: { ...adr, task: { ...adr.task, pending_decision: pending }, pending_decision: pending },
    },
    [`POST /api/tasks/${id}/approve`]: { body: adr },
  });
  const guard = attachConsoleGuard(page);
  await page.goto(`/tasks/${id}/thread`);
  const block = page.getByRole("article", { name: /^Decisión pendiente/ });
  const send = block.getByRole("button", { name: "Responder" });
  await expect(send).toBeDisabled();
  await block.getByLabel("Tu respuesta").fill("Sin historial");
  await captureMobileEvidence(page, "open-decision");
  await expectHealthyView(page, "open-decision", guard);
  await send.click();
  await expect
    .poll(
      () => controller.requests.find((r) => r.pathname === `/api/tasks/${id}/approve`)?.bodyJson,
    )
    .toEqual({ note: "Sin historial" });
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

test("dividing an item says what each part keeps and what happens to the original", async ({ page }) => {
  const id = session.session.session_id;
  const proposals = [
    { title: "Guardar el valor", summary: "El valor se conserva", details_md: "", priority: "P1",
      criteria: ["CA-1", "CA-2"], allowed: ["src/export/"] },
    { title: "Avisar", summary: "Llega un aviso", details_md: "", priority: "P2",
      criteria: ["CA-3"], allowed: [] },
  ];
  const controller = await mockApi(page, {
    [`GET /api/discovery/sessions/${id}`]: {
      body: {
        session: {
          ...session.session, status: "ACTIVE", backlog_item_id: item.item_id,
          backlog_item_kind: "feature", latest_split: proposals,
        },
      },
    },
    "GET /api/backlog": { body: { items: [item] } },
    [`POST /api/discovery/sessions/${id}/apply-split`]: {
      body: { phase: { ...item, status: "ARCHIVED" }, items: [item, item], session: null },
    },
  });
  const guard = attachConsoleGuard(page);
  await page.goto(`/discovery/${id}`);
  await expect(page.getByText("Conserva CA-1, CA-2")).toBeVisible();
  await expect(page.getByText("Solo cambia src/export/")).toBeVisible();
  await expect(page.getByText(/sustituyen a la ficha original/)).toBeVisible();
  await expectHealthyView(page, "order-split", guard);
  await page.getByRole("button", { name: "Crear 2 specs en Backlog" }).click();
  await expect(page.getByRole("link", { name: "Ver ficha original" })).toBeVisible();
  const sent = controller.requests.find((r) => r.pathname.endsWith("/apply-split"))?.bodyJson;
  expect(sent).toMatchObject({ proposals });
});
