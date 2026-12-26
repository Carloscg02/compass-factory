import type { Page } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, send, test } from "./helpers/chatStack";

test.describe("An agent that changes code, against the real servers", () => {
  test.use({ published: true });

  const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });

  for (const theme of ["light", "dark"] as const) {
    test(`from the permission to the pull request, in ${theme}`, async ({ page, stack }, info) => {
      const guard = attachConsoleGuard(page);
      const shot = (name: string) => page.screenshot({ path: `test-results/work-${name}-${theme}-${info.project.name}.png` });
      await page.addInitScript((value) => localStorage.setItem("kband.theme", value), theme);
      await page.goto(`${stack.url}/chat/nuevo`);
      const permission = page.getByRole("combobox", { name: "Permiso" });
      await expect(permission).toHaveValue("read");
      await permission.selectOption({ label: "Cambiar código en una copia" });
      await expectHealthyView(page, `work-new-${theme}`, guard);
      await shot("new");
      await send(page, "trabaja buenos días");
      await page.waitForURL(/\/chat\/[0-9a-f]{32}$/);
      await expect(page.getByText("Hecho.")).toBeVisible();
      await expect(page.getByText("demo · fake · cambia código")).toBeVisible();
      await expectHealthyView(page, `work-thread-${theme}`, guard);
      await shot("thread");

      await button(page, "Ver cambios").click();
      await expect(page.getByText("print('buenos días')")).toBeVisible();
      expect(stack.repoStatus()).toBe("");
      await expectHealthyView(page, `work-changes-${theme}`, guard);
      await shot("changes");
      await page.getByRole("textbox", { name: "Título del PR" }).fill("Saluda por la mañana");
      await button(page, "Crear PR").click();
      await expect(page.getByText("Los cambios ya están en el PR.")).toBeVisible();
      await expect(page.getByRole("link", { name: "Ver el PR en GitHub" })).toHaveAttribute("href", /\/pull\/7$/);
      await expectHealthyView(page, `work-proposed-${theme}`, guard);
      await shot("proposed");
      expect(stack.proposed()).toEqual(["Saluda por la mañana", "Primero"]);
      expect(stack.repoStatus()).toBe("");

      // It goes on after a restart, with what it had done.
      await page.getByRole("button", { name: "Cerrar" }).click();
      await stack.killChat();
      await stack.startChat();
      await page.reload();
      await button(page, "Ver cambios").click();
      await expect(button(page, "Actualizar PR")).toBeEnabled();
      await button(page, "Descartar").click();
      await expect(page.getByRole("dialog", { name: "¿Descartar los cambios?" })).toBeVisible();
      await shot("discard");
      await button(page, "Descartar").click();
      await expect(page.getByRole("dialog")).toHaveCount(0);
      await expect(button(page, "Ver cambios")).toHaveCount(0);
    });
  }

  test("a thread that reads is let to change code later", async ({ page, stack }) => {
    await page.goto(`${stack.url}/chat/nuevo`);
    await send(page, "trabaja");
    await expect(page.getByText("Solo leo.")).toBeVisible();
    await expect(button(page, "Ver cambios")).toHaveCount(0);
    await page.getByRole("button", { name: "Opciones del hilo" }).click();
    await page.getByRole("combobox", { name: "Permiso" }).selectOption({ label: "Cambiar código en una copia" });
    await button(page, "Guardar").click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await send(page, "trabaja ahora");
    await expect(page.getByText("Hecho.")).toBeVisible();
    await button(page, "Ver cambios").click();
    await expect(page.getByText("print('ahora')")).toBeVisible();
  });
});
