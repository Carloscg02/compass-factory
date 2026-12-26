import { expect, test } from "@playwright/test";
import completed from "../fixtures/api/task-completed.json" with { type: "json" };
import { makeDiagnostics, makePause } from "../fixtures/retryDiagnostics";
import { attachConsoleGuard, captureMobileEvidence, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

test("a paused review explains itself and offers a bounded decision", async ({ page }) => {
  const id = completed.task.task_id;
  const pause = makePause();
  const diagnostics = makeDiagnostics({ task_id: id, pause });
  await mockApi(page, {
    [`GET /api/tasks/${id}`]: {
      body: {
        ...completed,
        task: { ...completed.task, status: "FAILED", current_stage: "code_audit" },
        retry_diagnostics: diagnostics,
      },
    },
    [`GET /api/tasks/${id}/retry-plan`]: { body: diagnostics },
  });
  const guard = attachConsoleGuard(page);
  await page.goto(`/tasks/${id}/thread`);

  const recovery = page.getByRole("region", { name: "Recuperación" });
  await expect(recovery.getByText("En pausa en code_audit")).toBeVisible();
  for (const option of pause.options) {
    await expect(recovery.getByText(option.description)).toBeVisible();
  }
  await recovery.scrollIntoViewIfNeeded();
  await captureMobileEvidence(page, "review-pause");
  await expectHealthyView(page, "review-pause", guard);

  await recovery.getByRole("button", { name: "Continuar o cambiar modelo" }).click();
  const sheet = page.getByRole("dialog", { name: "Continuar tras la pausa" });
  await expect(sheet.getByLabel("Correcciones permitidas")).toHaveValue("1");
  await expect(sheet.getByRole("button", { name: "Continuar con tope" })).toBeEnabled();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
    ),
  ).toBe(true);
  expect(guard.errors).toEqual([]);
});
