import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, newThread, send, test } from "./helpers/chatStack";

test.describe("Managing threads, against the real servers", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`find, rename and delete in ${theme}`, async ({ page, stack }, info) => {
      const guard = attachConsoleGuard(page);
      const shot = (name: string) => page.screenshot({ path: `test-results/manage-${name}-${theme}-${info.project.name}.png` });
      const listed = async () => {
        await page.goto(`${stack.url}/chat`);
        return page.getByRole("navigation", { name: "Hilos del chat" });
      };
      await page.addInitScript((value) => localStorage.setItem("kband.theme", value), theme);
      await newThread(page, stack, "¿Cómo se guarda la migración de los avisos leídos cuando la tabla ya existe?");
      await expect(page.getByText(/^Listo/)).toBeVisible();
      const id = await newThread(page, stack, "hola");
      await expect(page.getByText(/^Listo/)).toBeVisible();

      await page.getByRole("button", { name: "Opciones del hilo" }).click();
      await page.getByRole("textbox", { name: "Nombre" }).fill("Saludo de prueba");
      await expectHealthyView(page, `manage-options-${theme}`, guard);
      await shot("options");
      await page.getByRole("button", { name: "Guardar" }).click();
      await expect(page.getByRole("heading", { level: 1, name: "Saludo de prueba" })).toBeVisible();

      let nav = await listed();
      await expect(nav.getByRole("listitem")).toHaveCount(2);
      await nav.getByRole("searchbox").fill("MIGRACION recibido");
      await expect(nav.getByRole("list", { name: "Resultados" }).getByRole("listitem")).toHaveCount(1);
      await expectHealthyView(page, `manage-search-${theme}`, guard);
      await shot("search");
      await nav.getByRole("searchbox").fill("saludo");
      await nav.getByRole("link", { name: /Saludo de prueba/ }).click();
      await expect(page).toHaveURL(new RegExp(id));

      await page.getByRole("button", { name: "Opciones del hilo" }).click();
      await page.getByRole("button", { name: "Borrar hilo" }).click();
      await expect(page.getByText(/No se puede deshacer/)).toBeVisible();
      await expectHealthyView(page, `manage-delete-${theme}`, guard);
      await shot("delete");
      await page.getByRole("button", { name: "Borrar", exact: true }).click();
      await expect(page).toHaveURL(/\/chat$/);
      nav = await listed();
      await expect(nav.getByRole("listitem")).toHaveCount(1);
    });
  }

  test("another screen learns that the thread was deleted, awake or asleep", async ({ page, stack }) => {
    const id = await newThread(page, stack, "hola");
    await expect(page.getByText(/^Listo/)).toBeVisible();
    const asleep = await page.context().newPage();
    await asleep.goto(page.url());
    await expect(asleep.getByText(/^Listo/)).toBeVisible();
    const remove = (thread: string) =>
      page.evaluate((where) => fetch(where, { method: "DELETE" }).then((r) => r.status), `/api/chat/threads/${thread}`);

    expect(await remove(id)).toBe(204);
    await expect(page.getByText("Este hilo ya no existe")).toBeVisible();
    // If it was still connecting, it finds out in its next look: one every five seconds.
    await expect(asleep.getByText("Este hilo ya no existe")).toBeVisible({ timeout: 15_000 });

    const other = await newThread(asleep, stack, "otra");
    await expect(asleep.getByText(/^Listo/)).toBeVisible();
    await asleep.context().setOffline(true);
    stack.cut();
    await expect(asleep.getByText("Recuperando la conexión del hilo…")).toBeVisible();
    await stack.remove(other);
    stack.restore();
    await asleep.context().setOffline(false);
    await expect(asleep.getByText("Este hilo ya no existe")).toBeVisible({ timeout: 15_000 });
  });

  test("an answer in progress has to be stopped before deleting", async ({ page, stack }) => {
    await newThread(page, stack, "eco 400 20");
    await page.getByRole("button", { name: "Opciones del hilo" }).click();
    await page.getByRole("button", { name: "Borrar hilo" }).click();
    await expect(page.getByRole("button", { name: "Borrar", exact: true })).toBeDisabled();
    await page.getByRole("button", { name: "Cancelar" }).click();
    await page.getByRole("button", { name: "Cerrar" }).click();
    await page.getByRole("button", { name: "Detener" }).click();
    await expect(page.getByRole("button", { name: "Enviar", exact: true })).toBeVisible();
    await send(page, "hola");
    await expect(page.getByText(/^Listo/)).toBeVisible();
  });
});
