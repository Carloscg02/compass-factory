import { expect, test } from "@playwright/test";
import completed from "../fixtures/api/task-completed.json" with { type: "json" };
import { attachConsoleGuard, captureMobileEvidence, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

test("Hilo wraps an unbroken run summary without hiding its evidence", async ({ page }) => {
  const summary = "revision=" + "a1b2c3d4".repeat(12);
  await mockApi(page, {
    [`GET /api/tasks/${completed.task.task_id}`]: {
      body: { ...completed, step_runs: [{ ...completed.step_runs[0], summary }] },
    },
  });
  const guard = attachConsoleGuard(page);
  await page.goto(`/tasks/${completed.task.task_id}/thread`);
  const text = page.getByText(summary, { exact: true });
  await expect(text).toBeVisible();
  expect(await text.evaluate((p) => p.scrollWidth <= p.clientWidth)).toBe(true);
  expect(await expectHealthyView(page, "thread-summary", guard)).toContain(summary);
});

test("Hilo shows Markdown, on-demand long detail and historical warning without overflow", async ({
  page,
}) => {
  const taskId = completed.task.task_id;
  const longOutput =
    "detalle largo de la etapa\n".repeat(220) + "CRITERIO_FINAL_VISIBLE_AL_FINAL";
  const longToken = "revision=" + "a1b2c3d4".repeat(40);
  const detailBody = {
    ...completed,
    task: {
      ...completed.task,
      context_brief: "## Contexto sintético\n\n**Brief** legible en móvil.",
    },
    step_runs: [
      {
        ...completed.step_runs[0],
        id: 41,
        stage_id: "spec",
        summary: "## Etapa spec\n\n**Resumen** histórico recortado.",
        has_full_output: false,
        output_char_count: null,
        summary_truncated: true,
      },
      {
        ...completed.step_runs[0],
        id: 42,
        stage_id: "build",
        summary: `## Etapa build\n\n- punto uno\n- punto dos\n\n${longToken}`,
        has_full_output: true,
        output_char_count: longOutput.length,
        summary_truncated: false,
      },
    ],
  };
  const api = await mockApi(page, {
    [`GET /api/tasks/${taskId}`]: { body: detailBody },
    [`GET /api/tasks/${taskId}/steps/42/output`]: {
      body: {
        step_id: 42,
        stage_id: "build",
        output: longOutput,
        char_count: longOutput.length,
      },
    },
  });
  const guard = attachConsoleGuard(page);
  await page.goto(`/tasks/${taskId}/thread`);

  await expect(page.getByRole("heading", { name: "Contexto sintético" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Etapa spec" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Etapa build" })).toBeVisible();
  await expect(page.getByText("Resumen").first()).toBeVisible();
  await expect(page.getByText("Brief").first()).toBeVisible();
  await expect(page.getByText(/Recorte histórico/i)).toBeVisible();

  const detailRequestsBefore = api.requests.filter((r) =>
    r.pathname.endsWith("/steps/42/output"),
  );
  expect(detailRequestsBefore).toHaveLength(0);

  const detailButton = page.getByRole("button", { name: "Ver detalle completo" });
  await expect(detailButton).toBeVisible();
  const box = await detailButton.boundingBox();
  expect(box).not.toBeNull();
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);

  await detailButton.click();
  await expect(page.getByText("CRITERIO_FINAL_VISIBLE_AL_FINAL")).toBeVisible();
  await expect(page.getByText("Resumen").first()).toBeVisible();
  expect(
    api.requests.filter((r) => r.pathname.endsWith("/steps/42/output")).length,
  ).toBe(1);

  expect(
    await page.locator("#thread-steps [style], #thread-context [style]").count(),
  ).toBe(0);

  const snapshot = await expectHealthyView(page, "thread-legible", guard);
  expect(snapshot).toContain("Recorte histórico");
  expect(snapshot).toContain("CRITERIO_FINAL_VISIBLE_AL_FINAL");
  await captureMobileEvidence(page, "thread-summary");
});

test("Hilo explains failed check causes per row without overflow and keeps detail reachable", async ({
  page,
}) => {
  const taskId = completed.task.task_id;
  const output = "$ pytest -q\nexit_code: 1\nPRUEBA_DETALLE_VISIBLE";
  const baseStep = completed.step_runs[0];
  const detailBody = {
    ...completed,
    step_runs: [
      {
        ...baseStep,
        id: 61,
        stage_id: "check",
        role: null,
        runner: "subprocess_checker",
        model: null,
        attempt: 1,
        exit_code: 127,
        status: "failure",
        failure_cause: "infrastructure",
        summary: "Sin herramientas del entorno",
        error: "bash: pytest: command not found",
        has_full_output: false,
        output_char_count: null,
        summary_truncated: false,
      },
      {
        ...baseStep,
        id: 62,
        stage_id: "build",
        role: "builder",
        runner: "opencode",
        model: "sonnet",
        attempt: 1,
        exit_code: 0,
        status: "success",
        failure_cause: null,
        summary: "Etapa ajena intercalada",
        error: "exit 127 checks failed",
        has_full_output: false,
        output_char_count: null,
        summary_truncated: false,
      },
      {
        ...baseStep,
        id: 63,
        stage_id: "verify",
        role: null,
        runner: "docker_checker",
        model: null,
        attempt: 2,
        exit_code: 1,
        status: "failure",
        failure_cause: "checks",
        summary: "Comprobación del candidato",
        error: "1 failed",
        has_full_output: true,
        output_char_count: output.length,
        summary_truncated: false,
      },
      {
        ...baseStep,
        id: 64,
        stage_id: "check",
        role: null,
        runner: "subprocess_checker",
        model: null,
        attempt: 3,
        exit_code: 0,
        status: "success",
        failure_cause: null,
        summary: "pytest y ruff en verde.",
        error: null,
        has_full_output: false,
        output_char_count: null,
        summary_truncated: false,
      },
    ],
  };
  await mockApi(page, {
    [`GET /api/tasks/${taskId}`]: { body: detailBody },
    [`GET /api/tasks/${taskId}/steps/63/output`]: {
      body: {
        step_id: 63,
        stage_id: "verify",
        output,
        char_count: output.length,
      },
    },
  });
  const guard = attachConsoleGuard(page);
  await page.goto(`/tasks/${taskId}/thread`);

  const rows = page.getByRole("list", { name: "Historial de etapas" }).locator("li");
  await expect(rows).toHaveCount(4);
  const infrastructureRow = rows.filter({ hasText: "bash: pytest: command not found" });
  const checksRow = rows.filter({ hasText: "Comprobación del candidato" });
  const successRow = rows.filter({ hasText: "pytest y ruff en verde." });
  const unrelatedRow = rows.filter({ hasText: "Etapa ajena intercalada" });

  const infrastructureLabel = infrastructureRow.getByText("Fallo del entorno");
  const checksLabel = checksRow.getByText("Comprobación fallida");
  await expect(infrastructureLabel).toBeVisible();
  await expect(checksLabel).toBeVisible();
  await expect(infrastructureRow.getByText("Comprobación fallida")).toHaveCount(0);
  await expect(checksRow.getByText("Fallo del entorno")).toHaveCount(0);
  await expect(successRow.getByText(/Fallo del entorno|Comprobación fallida/)).toHaveCount(0);
  await expect(unrelatedRow.getByText(/Fallo del entorno|Comprobación fallida/)).toHaveCount(0);

  await expect(infrastructureRow.getByText("exit 127")).toBeVisible();
  await expect(checksRow.getByText("exit 1")).toBeVisible();
  await expect(checksRow.getByText(/intento 2/)).toBeVisible();

  for (const label of [infrastructureLabel, checksLabel]) {
    expect(await label.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  }

  const snapshot = await expectHealthyView(page, "thread-failure-cause", guard);
  expect(snapshot).toContain("Fallo del entorno");
  expect(snapshot).toContain("Comprobación fallida");

  await checksRow.getByRole("button", { name: "Ver detalle completo" }).click();
  await expect(page.getByText("PRUEBA_DETALLE_VISIBLE")).toBeVisible();
  await expect(checksLabel).toBeVisible();
  await expectHealthyView(page, "thread-failure-cause-detail", guard);
  await captureMobileEvidence(page, "thread-failure-cause");
});
