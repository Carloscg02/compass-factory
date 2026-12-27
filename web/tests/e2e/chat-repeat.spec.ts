import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, send, test } from "./helpers/chatStack";

test.describe("A thread that repeats, against the real servers", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`waits, is done when asked and when it is its time, and stops, in ${theme}`, async ({ page, stack }, info) => {
      const guard = attachConsoleGuard(page);
      const shot = (name: string) => page.screenshot({ path: `test-results/repeat-${name}-${theme}-${info.project.name}.png` });
      await page.addInitScript((value) => {
        if (location.protocol !== "about:") localStorage.setItem("kband.theme", value);
      }, theme);
      await page.goto(`${stack.url}/chat/nuevo`);
      await page.getByRole("combobox", { name: "Repositorio" }).selectOption({ label: "Ninguno · chat general" });
      await page.getByRole("combobox", { name: "Repetir" }).selectOption({ label: "Cada semana" });
      await page.getByRole("combobox", { name: "Día" }).selectOption({ label: "Viernes" });
      await page.getByLabel("Hora").fill("08:30");
      await expect(page.getByText(/^Cada viernes, 08:30\./)).toBeVisible();
      await expectHealthyView(page, `repeat-new-${theme}`, guard);
      await shot("new");
      await send(page, "Resume las noticias.");
      await page.waitForURL(/\/chat\/[0-9a-f]{32}$/);
      const id = new URL(page.url()).pathname.split("/")[2];
      await expect(page.getByText(/^Programada: cada viernes, 08:30\. La primera vez, el viernes/)).toBeVisible();
      const now = page.getByRole("button", { name: "Hacerla ahora" });
      await expect(now).toBeEnabled();
      await page.waitForTimeout(1000);
      await expect(page.getByText(/^Listo/)).toHaveCount(0);
      await expectHealthyView(page, `repeat-arranged-${theme}`, guard);
      await shot("arranged");
      await now.click();
      await expect(page.getByText(/^Listo/)).toHaveCount(1);
      await expect(page.getByText(/^Tarea periódica · /)).toHaveCount(1);
      await expect(now).toHaveCount(0);

      // With the page closed: nobody is in front when its time comes.
      await page.goto("about:blank");
      await stack.sleepUntilDue(id);
      await page.goto(`${stack.url}/chat/${id}`);
      await expect(page.getByText(/^Tarea periódica · /)).toHaveCount(2, { timeout: 15_000 });
      await expect(page.getByText(/^Listo/)).toHaveCount(2);
      await expectHealthyView(page, `repeat-thread-${theme}`, guard);
      await shot("thread");

      await page.getByRole("button", { name: "Opciones del hilo" }).click();
      await expect(page.getByText(/Próxima vez: viernes/)).toBeVisible();
      await expectHealthyView(page, `repeat-options-${theme}`, guard);
      await expect(page.getByRole("button", { name: "Hacerla ahora" })).toBeVisible();
      await shot("options");
      const pause = page.getByRole("switch", { name: "En pausa" });
      await pause.click();
      await expect(pause).toBeChecked();
      await page.getByRole("button", { name: "Guardar" }).click();
      await expect(page.getByText(/en pausa/).first()).toBeVisible();
      await page.goto(`${stack.url}/chat`);
      await expect(page.getByRole("list", { name: "Hilos" }).getByText("En pausa")).toBeVisible();
      await shot("list");
      expect((await stack.items(id)).items.filter(({ kind }) => kind === "user")).toHaveLength(3);
    });
  }
});
