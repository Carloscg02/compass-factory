import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, newThread, test } from "./helpers/chatStack";

const ANSWER = '[data-role="assistant"]';

test.describe("The chat knows the projects, against the real servers", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`from a stopped task to an answer about it, in ${theme}`, async ({ page, stack }, info) => {
      stack.seedTasks();
      const guard = attachConsoleGuard(page);
      const shot = (name: string) => page.screenshot({ path: `test-results/state-${name}-${theme}-${info.project.name}.png` });
      await page.addInitScript((value) => localStorage.setItem("kband.theme", value), theme);

      await page.goto(`${stack.url}/tasks/task-00000000f1`);
      await expect(page.getByRole("link", { name: "Preguntar en el chat" })).toBeVisible();
      await expectHealthyView(page, `state-task-${theme}`, guard);
      await shot("task");
      await page.getByRole("link", { name: "Preguntar en el chat" }).click();
      const field = page.getByRole("textbox", { name: "Mensaje" });
      await expect(field).toHaveValue(/Por qué se detuvo/);
      await expectHealthyView(page, `state-new-${theme}`, guard);
      await shot("new-task");
      // The scripted agent repeats everything it has been told.
      await field.fill("recuerda");
      await page.getByRole("button", { name: "Enviar", exact: true }).click();
      await expect(page.getByText(/^Listo/)).toBeVisible();
      await expect(page.locator(ANSWER)).toContainText("no such column: avisos.leido");
      await expect(page.getByText(/^Ha leído el estado de tus proyectos a las \d\d:\d\d/)).toBeVisible();
      await expectHealthyView(page, `state-thread-${theme}`, guard);

      // A link in the answer goes to that page of kband, in the same window.
      await page.locator(ANSWER).getByRole("link", { name: "Limpieza de avisos antiguos" }).click();
      await expect(page).toHaveURL(/\/tasks\/task-00000000a1/);
      expect(page.context().pages()).toHaveLength(1);
      await page.goto(`${stack.url}/tasks/task-00000000f1`);
      await expect(page.getByRole("list", { name: "Conversaciones" }).getByRole("link")).toHaveCount(1);
      await expectHealthyView(page, `state-task-threads-${theme}`, guard);
    });
  }

  test("the usual questions go with one tap", async ({ page, stack }, info) => {
    stack.seedTasks();
    const guard = attachConsoleGuard(page);
    await page.goto(`${stack.url}/chat/nuevo`);
    await expect(page.getByRole("button", { name: "¿Qué hago ahora?" })).toBeVisible();
    await expectHealthyView(page, "state-quick", guard);
    await page.screenshot({ path: `test-results/state-quick-${info.project.name}.png` });
    await page.getByRole("button", { name: "¿Cómo va todo?" }).click();
    await expect(page.locator(ANSWER)).toContainText("Recibido: ¿Cómo va todo?");
  });

  test("a thread is told again only when something changed", async ({ page, stack }) => {
    const note = page.getByText(/^Ha leído el estado/);
    await newThread(page, stack, "hola");
    await expect(page.getByText(/^Listo/)).toHaveCount(1);
    const say = async (count: number) => {
      await page.getByRole("textbox", { name: "Mensaje" }).fill("hola");
      await page.getByRole("button", { name: "Enviar", exact: true }).click();
      await expect(page.getByText(/^Listo/)).toHaveCount(count);
    };
    await say(2);
    await expect(note).toHaveCount(1);
    stack.seedTasks();
    await say(3);
    await expect(note).toHaveCount(2);
  });
});
