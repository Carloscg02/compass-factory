import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { expect, newThread, send, test } from "./helpers/chatStack";

const DETAILS = ["## Objetivo", "Que la cola no espere entre tareas.", "", "## Criterios", "- Una tarea empieza en menos de un segundo.", "- Si falla, se dice por qué."].join("\n");
const ITEM = { repo_alias: "demo", title: "Cola más rápida", summary: "Menos espera entre tareas.", details_md: DETAILS, priority: "P1" };

test.describe("Backlog items from the chat, against the real servers", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`discusses an item and updates it, in ${theme}`, async ({ page, stack }, info) => {
      const guard = attachConsoleGuard(page);
      const shot = (name: string) => page.screenshot({ path: `test-results/cards-${name}-${theme}-${info.project.name}.png` });
      await page.addInitScript((value) => localStorage.setItem("kband.theme", value), theme);
      const [item] = await stack.backlog("POST", "", ITEM);
      await page.goto(`${stack.url}/backlog/${item.item_id}`);
      await page.getByRole("link", { name: "Discutir en el chat" }).click();
      await expect(page.getByRole("textbox", { name: "Mensaje" })).toHaveValue(/ficha/);
      await expectHealthyView(page, `cards-new-${theme}`, guard);
      await shot("new");
      await page.getByRole("button", { name: "Enviar", exact: true }).click();
      await expect(page.getByText(/^Listo/)).toBeVisible();
      await page.getByRole("button", { name: "Actualizar ficha" }).click();
      await expect(page.getByRole("region", { name: "Propuesta: Cola más rápida" })).toBeVisible();
      await expectHealthyView(page, `cards-proposal-${theme}`, guard);
      await shot("proposal");

      await page.getByRole("button", { name: "Revisar cambios" }).click();
      const changes = page.getByRole("table", { name: "Cambios en la ficha" });
      await expect(changes).toContainText("- Avisar al terminar.");
      await expect(page.getByText("+1", { exact: true })).toBeVisible();
      await expect(page.getByText("−0", { exact: true })).toBeVisible();
      await expectHealthyView(page, `cards-changes-${theme}`, guard);
      await shot("changes");
      await page.getByRole("radio", { name: "Editar" }).click();
      await expect(page.getByLabel("Detalles (Markdown)")).toHaveValue(/Avisar al terminar/);
      await expectHealthyView(page, `cards-edit-${theme}`, guard);
      await shot("edit");
      await page.getByRole("button", { name: "Guardar cambios" }).click();
      await expect(page.getByText("Guardada", { exact: true })).toBeVisible();
      const [saved] = await stack.backlog("GET", item.item_id);
      expect(saved.details_md).toBe(`${DETAILS}\n- Avisar al terminar.`);
      expect(saved.status).toBe("OPEN");

      await page.getByRole("link", { name: /Cola más rápida.*Abierta/ }).click();
      await expect(page.getByRole("link", { name: "Seguir en el chat" })).toBeVisible();
      await expect(page.getByRole("list", { name: "Conversaciones" }).getByRole("link")).toHaveCount(1);
      await expectHealthyView(page, `cards-item-${theme}`, guard);
      await shot("item");
    });
  }

  test("creates one item although the chat falls while saving", async ({ page, stack }) => {
    const id = await newThread(page, stack, "hola");
    await stack.finished(id);
    await page.getByRole("button", { name: "Crear ficha" }).click();
    await page.getByRole("button", { name: "Revisar y crear" }).click();
    await page.getByLabel("Título").fill("Aviso al acabar");
    await stack.killChat();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("button", { name: "Crear ficha" }).click();
    await expect(dialog.getByRole("alert")).toContainText("no está disponible");
    await expect(page.getByLabel("Título")).toHaveValue("Aviso al acabar");
    expect(await stack.backlog("GET")).toHaveLength(0);
    await stack.startChat();
    await dialog.getByRole("button", { name: "Crear ficha" }).click();
    await expect(page.getByRole("link", { name: "Aviso al acabar" })).toBeVisible({ timeout: 15_000 });
    const items = await stack.backlog("GET");
    expect(items.map(({ title, priority }) => [title, priority])).toEqual([["Aviso al acabar", "P1"]]);
  });

  test("never steps on what another screen saved", async ({ page, stack }) => {
    const [item] = await stack.backlog("POST", "", ITEM);
    await page.goto(`${stack.url}/chat/nuevo?ficha=${item.item_id}`);
    await page.getByRole("button", { name: "Enviar", exact: true }).click();
    await expect(page.getByText(/^Listo/)).toBeVisible();
    await page.getByRole("button", { name: "Actualizar ficha" }).click();
    await page.getByRole("button", { name: "Revisar cambios" }).click();
    await expect(page.getByRole("table")).toContainText("Avisar al terminar");
    await stack.backlog("PATCH", item.item_id, { summary: "Escrito en otra pantalla" });
    await page.getByRole("button", { name: "Guardar cambios" }).click();
    await expect(page.getByRole("alert")).toContainText("No se ha guardado nada");
    await expect(page.getByRole("table")).toContainText("Resumen: Escrito en otra pantalla");
    expect((await stack.backlog("GET", item.item_id))[0].summary).toBe("Escrito en otra pantalla");
    await page.getByRole("radio", { name: "Editar" }).click();
    await page.getByLabel("Resumen").fill("Escrito en otra pantalla");
    await page.getByRole("button", { name: "Guardar cambios" }).click();
    await expect(page.getByText("Guardada", { exact: true })).toBeVisible();
    const [saved] = await stack.backlog("GET", item.item_id);
    expect([saved.summary, saved.details_md.includes("Avisar al terminar")]).toEqual(["Escrito en otra pantalla", true]);
  });

  test("a wrong answer is said and can be asked again", async ({ page, stack }) => {
    await newThread(page, stack, "ficha-cortada");
    await page.getByRole("button", { name: "Crear ficha" }).click();
    await expect(page.getByText("El agente no ha escrito una ficha completa.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Revisar y crear" })).toHaveCount(0);
    await page.getByRole("button", { name: "Pedirla otra vez" }).click();
    await expect(page.getByText("El agente no ha escrito una ficha completa.")).toHaveCount(2);
    await send(page, "hola");
    await expect(page.getByText("Recibido: hola")).toBeVisible();
  });
});
