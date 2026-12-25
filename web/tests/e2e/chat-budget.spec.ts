import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, send, test } from "./helpers/chatStack";

test.describe("An agent that costs money, against the real servers", () => {
  test.use({ paid: 2 });

  for (const theme of ["light", "dark"] as const) {
    test(`says what is left and stops when nothing is, in ${theme}`, async ({ page, stack }, info) => {
      const guard = attachConsoleGuard(page);
      const shot = (name: string) => page.screenshot({ path: `test-results/budget-${name}-${theme}-${info.project.name}.png` });
      await page.addInitScript((value) => localStorage.setItem("kband.theme", value), theme);
      await page.goto(`${stack.url}/chat/nuevo`);
      await page.getByRole("combobox", { name: "Agente" }).selectOption({ label: "Codex · de pago" });
      await expect(page.getByText("Agente de pago: quedan 2 mensajes este mes.")).toBeVisible();
      await expectHealthyView(page, `budget-new-${theme}`, guard);
      await shot("new");

      await send(page, "hola");
      await page.waitForURL(/\/chat\/[0-9a-f]{32}$/);
      await expect(page.getByText(/^Listo/)).toBeVisible();
      await expect(page.getByText("Agente de pago: queda 1 mensaje este mes.")).toBeVisible();
      await shot("left");
      await send(page, "otra");
      await expect(page.getByText(/^Listo/)).toHaveCount(2);
      await expect(page.getByText(/ya ha usado sus llamadas de pago de este mes/)).toBeVisible();
      await page.getByRole("textbox", { name: "Mensaje" }).fill("y otra");
      await expect(page.getByRole("button", { name: "Enviar", exact: true })).toBeDisabled();
      await expect(page.getByRole("button", { name: "Crear ficha" })).toBeDisabled();
      await expectHealthyView(page, `budget-spent-${theme}`, guard);
      await shot("spent");

      // Those that cost nothing go on.
      await page.goto(`${stack.url}/chat/nuevo`);
      await page.getByRole("combobox", { name: "Agente" }).selectOption({ label: "Simulado" });
      await send(page, "hola");
      await page.waitForURL(/\/chat\/[0-9a-f]{32}$/);
      await expect(page.getByText(/^Listo/)).toBeVisible();
      await expect(page.getByText(/de pago/)).toHaveCount(0);
    });
  }
});
