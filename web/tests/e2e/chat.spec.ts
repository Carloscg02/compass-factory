import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, newThread, send, test } from "./helpers/chatStack";

const echo = (count: number) => Array.from({ length: count }, (_, n) => `${n}·🙂`).join(" ");
const ANSWER = '[data-role="assistant"]';
const USER = '[data-role="user"]';

test.describe("Chat against the real servers", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`from the empty list to an answer, in ${theme}`, async ({ page, stack }, info) => {
      const guard = attachConsoleGuard(page);
      await page.addInitScript((value) => localStorage.setItem("kband.theme", value), theme);
      await page.goto(stack.url);
      await page.getByRole("link", { name: "Chat" }).click();
      await expect(page.getByText("Aún no hay hilos")).toBeVisible();
      await expectHealthyView(page, `chat-empty-${theme}`, guard);

      await page.getByRole("button", { name: "Hilo nuevo" }).click();
      await expect(page.getByRole("combobox", { name: "Repositorio" })).toHaveValue("demo");
      await expectHealthyView(page, `chat-new-${theme}`, guard);
      await send(page, "markdown");
      await expect(page.getByText(/^Listo/)).toBeVisible();
      await expect(page.locator(`${ANSWER} pre`)).toContainText("def claim(store):");
      await send(page, "herramienta");
      await expect(page.getByText("Leer README.md")).toBeVisible();
      await send(page, "permiso");
      await expect(page.getByText("bloqueado: solo lectura")).toBeVisible();
      await expect(page.getByText(/^Listo/)).toHaveCount(3);
      await expectHealthyView(page, `chat-thread-${theme}`, guard);
      // The message box stays inside the screen, and nothing covers it.
      const box = await page.getByRole("textbox", { name: "Mensaje" }).boundingBox();
      expect(box && box.y + box.height).toBeLessThanOrEqual(page.viewportSize()?.height ?? 0);
      await page.screenshot({ path: `test-results/chat-thread-${theme}-${info.project.name}.png` });

      if (info.project.name === "mobile") {
        await expect(page.getByRole("navigation", { name: "Espacios" })).toBeHidden();
        await expect(page.getByRole("button", { name: "Hilo nuevo" })).toBeHidden();
        await page.getByRole("button", { name: "Volver a los hilos" }).click();
      }
      await expect(page.getByRole("list", { name: "Hilos" }).getByRole("link")).toHaveCount(1);
      await expectHealthyView(page, `chat-list-${theme}`, guard);
      await page.screenshot({ path: `test-results/chat-list-${theme}-${info.project.name}.png` });
    });
  }

  test("writes live and can be stopped", async ({ page, stack }) => {
    const id = await newThread(page, stack, "eco 400 10");
    await expect(page.locator(ANSWER)).toContainText("5·🙂");
    await page.getByRole("button", { name: "Detener" }).click();
    await expect(page.getByText(/^Detenido/)).toBeVisible();
    const { items } = await stack.items(id);
    const answer = items.find((item) => item.kind === "text")?.body.trim();
    await expect(page.locator(ANSWER)).toHaveText(answer ?? "");
  });

  test("network cuts neither lose nor repeat text", async ({ page, stack }) => {
    const id = await newThread(page, stack, "eco 250 20");
    await expect(page.locator(ANSWER)).toContainText("5·🙂");
    for (const pause of [150, 1200, 400]) {
      stack.cut();
      await page.waitForTimeout(pause);
      stack.restore();
      await page.waitForTimeout(500);
    }
    await stack.finished(id);
    await expect(page.locator(ANSWER)).toHaveText(echo(250), { timeout: 15_000 });
    await expect(page.locator(USER)).toHaveCount(1);
  });

  test("restarting kband does not interrupt the answer", async ({ page, stack }) => {
    const id = await newThread(page, stack, "eco 300 20");
    await expect(page.locator(ANSWER)).toContainText("5·🙂");
    await stack.killKband();
    await expect(page.getByText("Recuperando la conexión del hilo…")).toBeVisible();
    await stack.startKband();
    await stack.finished(id);
    await expect(page.locator(ANSWER)).toHaveText(echo(300), { timeout: 20_000 });
    await expect(page.getByText(/^Listo/)).toBeVisible();
  });

  test("the answer ends with the phone away and is whole on return", async ({ page, stack }) => {
    const id = await newThread(page, stack, "eco 80 20");
    await expect(page.locator(ANSWER)).toContainText("3·🙂");
    stack.cut();
    await stack.finished(id);
    stack.restore();
    await page.evaluate(() => window.dispatchEvent(new Event("pageshow")));
    await expect(page.locator(ANSWER)).toHaveText(echo(80), { timeout: 3000 });
  });

  test("the chat service falls: it is said, and the thread goes on", async ({ page, stack }) => {
    await newThread(page, stack, "eco 400 20");
    await expect(page.locator(ANSWER)).toContainText("5·🙂");
    await stack.killChat();
    await stack.startChat();
    await expect(page.getByText("El chat se reinició durante la respuesta.")).toBeVisible({ timeout: 20_000 });
    await send(page, "recuerda");
    // The agent still remembers the question whose answer was cut.
    await expect(page.locator(ANSWER).last()).toContainText(/eco 400 20 \|.*recuerda$/s);
  });

  test("with the chat service down kband still works", async ({ page, stack }) => {
    await stack.killChat();
    await page.goto(`${stack.url}/chat`);
    await expect(page.getByText("No se pudieron cargar los hilos")).toBeVisible({ timeout: 15_000 });
    await page.getByRole("link", { name: "Backlog" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Backlog" })).toBeVisible();
  });

  test("an unsent message is kept, and sending it again does not repeat it", async ({ page, stack }) => {
    const id = await newThread(page, stack, "hola");
    await expect(page.getByText(/^Listo/)).toBeVisible();
    stack.cut();
    await send(page, "segunda pregunta");
    await expect(page.getByText("El mensaje sigue aquí.")).toBeVisible();
    stack.restore();
    await page.getByRole("button", { name: "Reenviar" }).click();
    await expect(page.locator(ANSWER).last()).toHaveText("Recibido: segunda pregunta");
    expect((await stack.items(id)).items.filter((item) => item.kind === "user")).toHaveLength(2);
  });

  test("the draft survives a reload, and a long thread opens at its end", async ({ page, stack }) => {
    await newThread(page, stack, "markdown");
    for (let turn = 1; turn < 4; turn += 1) {
      await expect(page.getByText(/^Listo/)).toHaveCount(turn);
      await send(page, "markdown");
    }
    await expect(page.getByText(/^Listo/)).toHaveCount(4);
    const field = page.getByRole("textbox", { name: "Mensaje" });
    await field.fill("a medio escribir");
    await page.reload();
    await expect(field).toHaveValue("a medio escribir");
    await expect(page.getByText(/^Listo/).last()).toBeInViewport();
  });
});
