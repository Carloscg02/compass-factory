import { expect, test } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

function buildRichDiff(): string {
  const longLine = `const veryLongToken = "${"a".repeat(400)}";`;
  const manyLines = Array.from({ length: 405 }, (_, i) => `+export const item${i} = ${i};`).join("\n");

  return [
    "diff --git a/src/features/diff/DiffFile.tsx b/src/features/diff/DiffFile.tsx",
    "index 1111111..2222222 100644",
    "--- a/src/features/diff/DiffFile.tsx",
    "+++ b/src/features/diff/DiffFile.tsx",
    "@@ -1,2 +1,3 @@",
    " export function renderDiff() {",
    "-  return null;",
    `+  ${longLine}`,
    " }",
    "diff --git a/src/generated/large.ts b/src/generated/large.ts",
    "new file mode 100644",
    "index 0000000..3333333",
    "--- /dev/null",
    "+++ b/src/generated/large.ts",
    "@@ -0,0 +1,405 @@",
    manyLines,
    "diff --git a/public/icon.png b/public/icon.png",
    "new file mode 100644",
    "Binary files /dev/null and b/public/icon.png differ",
    "... (truncated after 65536 bytes)",
  ].join("\n");
}

test.describe("Diff subtab", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`renders multi-file diff with contained horizontal scroll & >400 line auto-collapse in ${theme}`, async ({
      page,
    }) => {
      await page.addInitScript((t) => localStorage.setItem("kband.theme", t), theme);

      await mockApi(page, {
        "GET /api/tasks/task-completed-004/diff": {
          status: 200,
          body: {
            task_id: "task-completed-004",
            source: "artifact_store",
            diff: buildRichDiff(),
          },
        },
      });

      const guard = attachConsoleGuard(page);
      await page.goto("/tasks/task-completed-004/diff");

      await expect(page.getByRole("heading", { level: 2, name: /Archivos modificados/ })).toBeVisible();
      await expect(page.getByText(/Diff truncado por el servidor/)).toBeVisible();

      const firstFileBtn = page.getByRole("button", { name: /DiffFile\.tsx/ });
      await expect(firstFileBtn).toHaveAttribute("aria-expanded", "true");

      const largeFileBtn = page.getByRole("button", { name: /large\.ts/ });
      await expect(largeFileBtn).toHaveAttribute("aria-expanded", "false");

      const binaryFileBtn = page.getByRole("button", { name: /icon\.png/ });
      await expect(binaryFileBtn).toContainText("Binary file");

      // Scroll overflow must stay strictly inside the diff block, never on documentElement
      const scrollMetrics = await page.evaluate(() => {
        const block = document.querySelector('[data-diff-scroll="true"]') as HTMLElement | null;
        return {
          pageOverflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
          blockOverflows: block ? block.scrollWidth > block.clientWidth : false,
        };
      });
      expect(scrollMetrics.pageOverflow).toBe(false);
      expect(scrollMetrics.blockOverflows).toBe(true);

      await expectHealthyView(page, `diff-populated-${theme}`, guard);

      // Large file can be expanded on click
      await largeFileBtn.click();
      await expect(largeFileBtn).toHaveAttribute("aria-expanded", "true");
    });
  }

  test("handles Loading, Error 500 -> Retry, and 404 Empty state", async ({ page }) => {
    let mode: "error" | "not_found" = "error";
    await mockApi(page, {
      "GET /api/tasks/task-completed-004/diff": () => {
        if (mode === "error") {
          return { status: 500, delayMs: 120, body: { detail: "Diff store unavailable" } };
        }
        return { status: 404, body: { detail: "No diff available" } };
      },
    });

    const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [500, 404] });
    await page.goto("/tasks/task-completed-004/diff");

    await expect(page.getByRole("status", { name: /Cargando diff/ })).toBeVisible();
    await expect(page.getByRole("alert").filter({ hasText: "Diff store unavailable" })).toBeVisible();

    mode = "not_found";
    await page.getByRole("button", { name: "Reintentar" }).click();
    await expect(page.getByText("Esta tarea aún no ha producido cambios")).toBeVisible();
    await expectHealthyView(page, "diff-empty", guard);
  });
});
