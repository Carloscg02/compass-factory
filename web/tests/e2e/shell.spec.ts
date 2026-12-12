import { expect, test } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

test.describe("AppShell", () => {
  test("navigates the 4 spaces with aria-current and the right chrome per viewport", async ({ page }, testInfo) => {
    await mockApi(page);
    const guard = attachConsoleGuard(page);
    await page.goto("/");
    const isMobile = testInfo.project.name === "mobile";

    const nav = page.getByRole("navigation", { name: "Espacios" });
    await expect(nav).toHaveCount(1); // only one visible nav per viewport
    await expect(nav).toBeVisible();

    const bar = await nav.boundingBox();
    if (isMobile) {
      // Bottom tab bar, full width, 44px+ targets.
      expect(bar!.y + bar!.height).toBeGreaterThanOrEqual(811);
      for (const label of ["Atención", "Backlog", "Discovery", "Fábrica"]) {
        const box = await nav.getByRole("link", { name: label }).boundingBox();
        expect(box!.height).toBeGreaterThanOrEqual(44);
      }
    } else {
      // 220px left rail.
      const rail = page.locator("aside");
      const railBox = await rail.boundingBox();
      expect(Math.round(railBox!.width)).toBe(220);
      expect(railBox!.x).toBe(0);
    }

    await expect(nav.getByRole("link", { name: "Atención" })).toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("heading", { level: 1, name: "Atención" })).toBeVisible();
    await expectHealthyView(page, "shell-attention", guard);

    await nav.getByRole("link", { name: "Backlog" }).click();
    await expect(page).toHaveURL(/\/backlog$/);
    await expect(nav.getByRole("link", { name: "Backlog" })).toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("heading", { level: 1, name: "Backlog" })).toBeVisible();
    await expectHealthyView(page, "shell-backlog", guard);

    await nav.getByRole("link", { name: "Discovery" }).click();
    await expect(page).toHaveURL(/\/discovery$/);
    await expect(nav.getByRole("link", { name: "Discovery" })).toHaveAttribute("aria-current", "page");
    await expect(page.getByRole("heading", { level: 1, name: "Discovery" })).toBeVisible();

    await nav.getByRole("link", { name: "Fábrica" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Fábrica" })).toBeVisible();
    await expectHealthyView(page, "shell-factory", guard);
  });

  test("theme preference persists and applies data-theme without flash", async ({ page }, testInfo) => {
    test.skip(testInfo.project.name === "mobile", "Theme toggle lives in the desktop rail (Fábrica on mobile, T11).");
    await mockApi(page);
    const guard = attachConsoleGuard(page);
    await page.goto("/");
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    await page.getByRole("radio", { name: "Tema oscuro" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    expect(bg).toBe("rgb(0, 0, 0)");
    await page.reload();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await expect(page.getByRole("radio", { name: "Tema oscuro" })).toHaveAttribute("aria-checked", "true");
    await expectHealthyView(page, "shell-dark", guard);
  });
});
