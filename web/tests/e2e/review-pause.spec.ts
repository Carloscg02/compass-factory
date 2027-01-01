import { expect, test } from "@playwright/test";
import completed from "../fixtures/api/task-completed.json" with { type: "json" };
import { makeDiagnostics, makePause } from "../fixtures/retryDiagnostics";
import { attachConsoleGuard, captureMobileEvidence, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

test("a paused review uses the unified screen without asking for a number", async ({ page }) => {
  const id = completed.task.task_id;
  const pause = makePause();
  const diagnostics = makeDiagnostics({ task_id: id, pause });
  await mockApi(page, {
    [`GET /api/tasks/${id}`]: {
      body: {
        ...completed,
        task: { ...completed.task, status: "FAILED", current_stage: "code_audit" },
        call_budget: { used: 5, limit: 5, remaining: 0, uncertain: 0, reason: null, resume: "" },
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
  await expect(recovery.getByRole("button", { name: "Continuar" })).toBeEnabled();
  await expect(recovery.getByRole("button", { name: "Dejarla aquí" })).toBeVisible();
  await expect(page.getByLabel("Correcciones permitidas")).toHaveCount(0);
  await expect(page.getByText(/Mes:/)).toHaveCount(0);
  await expect(page.getByText(/Experimentos/)).toHaveCount(0);
  await recovery.scrollIntoViewIfNeeded();
  await captureMobileEvidence(page, "review-pause");
  await expectHealthyView(page, "review-pause", guard);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
    ),
  ).toBe(true);
  expect(guard.errors).toEqual([]);
});
