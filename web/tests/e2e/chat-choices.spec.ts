import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, send, test } from "./helpers/chatStack";

test.describe("Choosing who answers, against the real servers", () => {
  test.use({ paid: -1 });

  for (const theme of ["light", "dark"] as const) {
    test(`a model for a new thread, and another later, in ${theme}`, async ({ page, stack }, info) => {
      const guard = attachConsoleGuard(page);
      const shot = (name: string) => page.screenshot({ path: `test-results/choices-${name}-${theme}-${info.project.name}.png` });
      const model = page.getByRole("combobox", { name: "Modelo" });
      const effort = page.getByRole("combobox", { name: "Razonamiento" });
      await page.addInitScript((value) => localStorage.setItem("kband.theme", value), theme);
      await page.goto(`${stack.url}/chat/nuevo`);
      await page.getByRole("combobox", { name: "Agente" }).selectOption({ label: "Codex · tu cuenta" });
      await expect(model).toHaveValue("fake/ciego");
      await model.selectOption({ label: "Listo" });
      await effort.selectOption({ label: "Alto" });
      // Nothing is counted when nobody has set a limit.
      await expect(page.getByText(/Usa tu cuenta/)).toHaveCount(0);
      await expectHealthyView(page, `choices-new-${theme}`, guard);
      await shot("new");

      await send(page, "hola");
      await page.waitForURL(/\/chat\/[0-9a-f]{32}$/);
      await expect(page.getByText("demo · codex · fake/listo")).toBeVisible();
      await page.getByRole("button", { name: "Opciones del hilo" }).click();
      await expect(model).toHaveValue("fake/listo");
      await expect(effort).toHaveValue("high");
      await model.selectOption({ label: "Ciego" });
      await expectHealthyView(page, `choices-thread-${theme}`, guard);
      await shot("thread");
      await page.getByRole("button", { name: "Guardar" }).click();
      await expect(page.getByText("demo · codex · fake/ciego")).toBeVisible();
      await page.reload();
      await expect(page.getByText("demo · codex · fake/ciego")).toBeVisible();

      // The next thread starts with the same.
      await page.goto(`${stack.url}/chat/nuevo`);
      await expect(model).toHaveValue("fake/listo");
      await page.getByRole("combobox", { name: "Agente" }).selectOption({ label: "Simulado" });
      await expect(model).toHaveValue("fake/ciego");
    });
  }
});
