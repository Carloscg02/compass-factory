import { attachConsoleGuard, captureMobileEvidence, expectHealthyView } from "./helpers/agentEyes";
import { expect, newThread, send, test } from "./helpers/chatStack";
import { mockApi } from "./helpers/mockApi";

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

test.describe("Filtering the chat by project", () => {
  test("filters threads, restores all on reload and keeps the open thread", async ({ page }) => {
    const demoId = "a".repeat(32);
    const billingId = "b".repeat(32);
    const generalId = "c".repeat(32);
    const now = Math.floor(Date.now() / 1000);
    const threads = [
      { id: demoId, title: "Hilo de demo", agent: "opencode", repo: "demo", status: "idle", rev: 4, updated_at: now, about: null },
      { id: billingId, title: "Hilo de pagos", agent: "opencode", repo: "pagos", status: "idle", rev: 4, updated_at: now, about: null },
      { id: generalId, title: "Hilo general", agent: "opencode", repo: "", status: "idle", rev: 4, updated_at: now, about: null },
    ];
    const item = {
      id: "d".repeat(32), pos: 1, rev: 1, kind: "text", body: "Respuesta sintética del hilo de demo",
      status: "done", client_id: null, created_at: now, thread_id: demoId, data: {},
    };
    await mockApi(page, {
      "GET /api/chat/status": { status: 200, body: { enabled: true } },
      "GET /api/chat/threads": { status: 200, body: threads },
      "GET /api/chat/meta": {
        status: 200,
        body: {
          agents: [{ name: "opencode", label: "opencode", images: false, billed: false, works: false }],
          repos: ["demo", "pagos"], general: true, schedules: true, waits: true, now,
        },
      },
      [`GET /api/chat/threads/${demoId}`]: {
        status: 200,
        body: { thread: threads[0], items: [item], more: false, rev: 4 },
      },
      [`GET /api/chat/threads/${demoId}/events`]: {
        status: 200,
        headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
        body: "retry: 60000\n: keepalive\n\n",
      },
    });
    const guard = attachConsoleGuard(page);
    await page.goto("/chat");
    const nav = page.getByRole("navigation", { name: "Hilos del chat" });
    const selector = nav.getByRole("combobox", { name: "Proyecto" });
    const list = nav.getByRole("list", { name: "Hilos" });
    await expect(selector).toHaveValue("");
    await expect(selector.locator("option")).toHaveText(["Todos los proyectos", "demo", "pagos"]);
    await expect(list.getByRole("listitem")).toHaveCount(3);

    await selector.selectOption("pagos");
    await expect(list.getByRole("listitem")).toHaveCount(1);
    await expect(nav.getByRole("link", { name: /Hilo de pagos/ })).toBeVisible();
    await expect(nav.getByRole("link", { name: /Hilo de demo/ })).toHaveCount(0);
    await expect(nav.getByRole("link", { name: /Hilo general/ })).toHaveCount(0);
    await expectHealthyView(page, "chat-project-filter", guard);
    await captureMobileEvidence(page, "chat-project-filter");

    await page.reload();
    const reloadedSelector = nav.getByRole("combobox", { name: "Proyecto" });
    await expect(reloadedSelector).toHaveValue("");
    await expect(nav.getByRole("list", { name: "Hilos" }).getByRole("listitem")).toHaveCount(3);

    await reloadedSelector.selectOption("demo");
    await nav.getByRole("link", { name: /Hilo de demo/ }).click();
    await expect(page).toHaveURL(new RegExp(demoId));
    await expect(page.getByRole("heading", { level: 1, name: "Hilo de demo" })).toBeVisible();
    await expect(page.getByText("Respuesta sintética del hilo de demo")).toBeVisible();

    if (test.info().project.name === "desktop") {
      const openSelector = page.getByRole("combobox", { name: "Proyecto" });
      await expect(openSelector).toBeVisible();
      await openSelector.selectOption("pagos");
      await expect(page).toHaveURL(new RegExp(demoId));
      await expect(page.getByRole("heading", { level: 1, name: "Hilo de demo" })).toBeVisible();
      await expect(page.getByText("Respuesta sintética del hilo de demo")).toBeVisible();
    } else {
      await page.getByRole("button", { name: "Volver a los hilos" }).click();
      await expect(page).toHaveURL(/\/chat$/);
      await expect(selector).toBeVisible();
    }
    await expectHealthyView(page, "chat-project-navigation", guard);
  });
});
