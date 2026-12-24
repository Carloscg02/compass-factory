import { expect, test } from "@playwright/test";
import completed from "../fixtures/api/task-completed.json" with { type: "json" };
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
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
