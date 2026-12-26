import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, send, test } from "./helpers/chatStack";

test.describe("A thread about no repository, against the real servers", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`is opened, read again after a restart and found, in ${theme}`, async ({ page, stack }, info) => {
      const guard = attachConsoleGuard(page);
      const shot = (name: string) => page.screenshot({ path: `test-results/general-${name}-${theme}-${info.project.name}.png` });
      await page.addInitScript((value) => localStorage.setItem("kband.theme", value), theme);
      await page.goto(`${stack.url}/chat/nuevo`);
      await page.getByRole("combobox", { name: "Repositorio" }).selectOption({ label: "Ninguno · chat general" });
      await expect(page.getByText("¿En qué te ayudo?")).toBeVisible();
      await expect(page.getByRole("combobox", { name: "Permiso" })).toHaveCount(0);
      await expectHealthyView(page, `general-new-${theme}`, guard);
      await shot("new");
      await send(page, "hola");
      await page.waitForURL(/\/chat\/[0-9a-f]{32}$/);
      await expect(page.getByText("Recibido: hola")).toBeVisible();
      await expect(page.getByText("General · fake")).toBeVisible();
      await expect(page.getByRole("button", { name: "Crear ficha" })).toHaveCount(0);
      await expectHealthyView(page, `general-thread-${theme}`, guard);
      await shot("thread");

      await stack.killChat();
      await stack.startChat();
      await page.reload();
      await send(page, "recuerda");
      await expect(page.getByText("hola | recuerda")).toBeVisible();
      await page.goto(`${stack.url}/chat`);
      await expect(page.getByText("General", { exact: true })).toBeVisible();
      await shot("list");
      // The next one starts where this one was.
      await page.goto(`${stack.url}/chat/nuevo`);
      await expect(page.getByRole("combobox", { name: "Repositorio" })).toHaveValue("");
    });
  }
});
