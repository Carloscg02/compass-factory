import { expect, test } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

for (const theme of ["light", "dark"] as const) {
  test(`kitchen primitives render healthy in ${theme}`, async ({ page }, testInfo) => {
    await mockApi(page);
    await page.addInitScript((t) => localStorage.setItem("kband.theme", t), theme);
    const guard = attachConsoleGuard(page);
    await page.goto("/_kitchen");
    await expect(page.getByRole("heading", { level: 1, name: "Kitchen" })).toBeVisible();

    // Brand, semantic labels, ADR rows, live row, 4 states.
    await expect(page.getByRole("img", { name: "kband" }).first()).toBeVisible();
    await expect(page.getByRole("progressbar", { name: /etapa 3 de 5/ })).toHaveAttribute("aria-valuenow", "60");
    const adr = page.getByRole("group", { name: "¿Dónde persistir las sesiones?" });
    await expect(adr.getByRole("radio")).toHaveCount(3);
    await adr.getByText("Redis").click();
    await expect(adr.getByRole("radio", { name: /Redis/ })).toBeChecked();
    await expect(page.getByRole("status", { name: "Cargando" })).toBeVisible();
    await expect(page.getByText("Nada requiere tu atención")).toBeVisible();
    await expect(page.getByRole("alert").filter({ hasText: "No se pudo cargar" })).toBeVisible();

    // Segmented radiogroup keyboard support.
    const filter = page.getByRole("radiogroup", { name: "Filtrar por estado" });
    await filter.getByRole("radio", { name: "Todas" }).focus();
    await page.keyboard.press("ArrowRight");
    await expect(filter.getByRole("radio", { name: "Activas" })).toHaveAttribute("aria-checked", "true");

    // Anti-Carditis: no shadows on canvas rows/sections.
    const shadows = await page.evaluate(() =>
      Array.from(document.querySelectorAll("main section *"))
        .filter((el) => getComputedStyle(el).boxShadow !== "none")
        .map((el) => el.className),
    );
    expect(shadows).toEqual([]);

    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    await expectHealthyView(page, `kitchen-${theme}`, guard);

    // Sheet (native dialog): opens, traps, closes with Escape.
    await page.getByRole("button", { name: "Nueva", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Nueva tarea" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByLabel("Título")).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath(`kitchen-sheet-${theme}.png`) });
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await page.screenshot({ path: testInfo.outputPath(`kitchen-${theme}.png`), fullPage: true });
  });
}
