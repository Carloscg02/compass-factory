import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, send, test } from "./helpers/chatStack";

test.describe("Connecting the agents of the person, with the real service and pretended programs", () => {
  test.use({ paid: 3 });

  for (const theme of ["light", "dark"] as const) {
    test(`connects one, talks to it and disconnects it, in ${theme}`, async ({ page, stack }, info) => {
      const guard = attachConsoleGuard(page);
      const shot = (name: string) => page.screenshot({ path: `test-results/accounts-${name}-${theme}-${info.project.name}.png` });
      await page.addInitScript((value) => localStorage.setItem("kband.theme", value), theme);
      await page.goto(`${stack.url}/chat/nuevo`);
      const door = page.getByRole("button", { name: /Tus agentes/ });
      await expect(door).toContainText("Conecta Claude o Antigravity");
      await shot("door");
      await door.click();
      const sheet = page.getByRole("dialog");
      await expect(sheet.getByText("Sin conectar")).toHaveCount(2);
      await shot("list");
      await expectHealthyView(page, `accounts-list-${theme}`, guard);

      await sheet.getByRole("button", { name: /Claude/ }).click();
      await sheet.getByRole("button", { name: "Conectar Claude" }).click();
      await expect(sheet.getByRole("link", { name: "Abrir la página de Claude" })).toHaveAttribute(
        "href",
        "https://claude.ai/oauth/authorize?a=1&b=2",
      );
      await sheet.getByRole("textbox", { name: /Pega aquí/ }).fill("malo");
      await expectHealthyView(page, `accounts-steps-${theme}`, guard);
      await shot("steps");
      await sheet.getByRole("button", { name: "Conectar", exact: true }).click();
      await expect(sheet.getByRole("alert")).toContainText("El código no vale o ha caducado");
      await shot("wrong");

      await sheet.getByRole("button", { name: "Empezar otra vez" }).click();
      // It goes on where it was after leaving to the page of the provider.
      await expect(sheet.getByRole("textbox", { name: /Pega aquí/ })).toBeVisible();
      await page.reload();
      await door.click();
      await sheet.getByRole("button", { name: /Claude/ }).click();
      await sheet.getByRole("textbox", { name: /Pega aquí/ }).fill(" bueno#1 ");
      await sheet.getByRole("button", { name: "Conectar", exact: true }).click();
      await expect(sheet.getByRole("status")).toContainText("Claude está conectado");
      await expectHealthyView(page, `accounts-done-${theme}`, guard);
      await shot("done");
      await sheet.getByRole("button", { name: "Cerrar" }).click();
      await expect(door).toContainText("Conectado: Claude");

      await page.getByRole("combobox", { name: "Agente" }).selectOption({ label: "Claude · tu cuenta" });
      await send(page, "lee");
      await page.waitForURL(/\/chat\/[0-9a-f]{32}$/);
      await expect(page.getByText("He leído: lee y 0 imágenes")).toBeVisible();
      await expect(page.getByText("Usa tu cuenta: quedan 2 mensajes este mes.")).toBeVisible();
      await shot("answer");

      await page.goto(`${stack.url}/chat/nuevo`);
      await door.click();
      await sheet.getByRole("button", { name: /Claude/ }).click();
      await sheet.getByRole("button", { name: "Desconectar" }).click();
      await shot("leaving");
      await sheet.getByRole("button", { name: "Sí, desconectar" }).click();
      await expect(sheet.getByRole("button", { name: "Conectar Claude" })).toBeVisible();
      await sheet.getByRole("button", { name: "Cerrar" }).click();
      await expect(page.getByRole("combobox", { name: "Agente" })).not.toContainText("Claude");
    });
  }
});
