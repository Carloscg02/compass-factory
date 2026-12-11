import { expect, test } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

test.describe("Realtime SSE", () => {
  test("ConnectionIndicator displays Reconectando… when /api/events aborts", async ({ page }, testInfo) => {
    await mockApi(page, {
      "GET /api/events": { abort: true },
    });
    const guard = attachConsoleGuard(page, { ignoreNetErrors: true });

    await page.goto("/");

    const indicator = page.getByRole("status").filter({ hasText: "Reconectando…" });
    await expect(indicator).toBeVisible();
    await expect(indicator).toHaveAttribute("data-realtime", "reconnecting");

    if (testInfo.project.name === "desktop") {
      await expect(page.locator("aside").getByRole("status")).toContainText("Reconectando…");
    } else {
      await expect(page.locator("header").getByRole("status")).toContainText("Reconectando…");
    }

    await expectHealthyView(page, "realtime-reconnecting", guard);
  });
});
