import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import type { BacklogItem } from "@/api/types";
import { BacklogView } from "@/features/backlog/BacklogView";
import { ChatView } from "@/features/chat/ChatView";
import { lineDiff } from "@/features/chat/lineDiff";
import type { ChatItem, ChatThread } from "@/features/chat/types";
import { AppShell } from "@/shell/AppShell";
import { server } from "./msw/server";

const CARD = { title: "Cola", summary: "Resumen", priority: "P1" as const, details_md: "- uno\n- dos" };
const ITEM: BacklogItem = {
  ...CARD, item_id: "bl-1", repo_alias: "demo", repo_path: "/r", parent_id: null, kind: "feature",
  status: "OPEN", position: 0, discovery_session_id: null, task_id: null, source_key: null,
  created_at: "2026-12-20T10:00:00Z", updated_at: "2026-12-20T10:00:00Z", task_status: null,
  discovery_status: null, content_rev: "r1",
};
const PHASE: BacklogItem = { ...ITEM, item_id: "bl-f", kind: "phase", title: "Fase 3", content_rev: "f" };
const THREAD: ChatThread = {
  id: "a".repeat(32), title: "¿Qué falta?", agent: "opencode", repo: "demo", status: "idle", rev: 9,
  updated_at: Date.now() / 1000, about: { item_id: "bl-1", title: "Cola" },
};
const FREE = { ...THREAD, title: "Charla", about: null };
const DRAFT = "d".repeat(32);
const item = (pos: number, fields: Partial<ChatItem>): ChatItem => ({
  id: `item-${pos}`, pos, rev: pos, kind: "text", body: "", status: "done", client_id: null, thread_id: "a".repeat(32), data: {}, ...fields,
});
const talk = [item(1, { kind: "user", body: "hola" }), item(2, { body: "Dime." }), item(3, { kind: "end", data: { reason: "end_turn" } })];
const proposal = (data: ChatItem["data"]) =>
  item(5, { id: DRAFT, kind: "draft", body: "Aquí va:\n\n<<<FICHA\nTítulo: Cola\nFICHA>>>", data });

class QuietEventSource {
  static last: QuietEventSource;
  readyState = 1;
  readonly listeners = new Map<string, (event: MessageEvent) => void>();
  constructor() {
    QuietEventSource.last = this;
  }
  addEventListener(type: string, listener: (event: MessageEvent) => void) {
    this.listeners.set(type, listener);
  }
  removeEventListener() {}
  close() {}
}

let backlog: BacklogItem[];
let saves: Record<string, unknown>[];

function serve(items: ChatItem[], thread: ChatThread = THREAD, threads: ChatThread[] = [thread]) {
  server.use(
    http.get("/api/chat/status", () => HttpResponse.json({ enabled: true })),
    http.get("/api/chat/meta", () => HttpResponse.json({ agents: [{ name: "opencode", label: "opencode" }], repos: ["demo"] })),
    http.get("/api/chat/threads", () => HttpResponse.json(threads)),
    http.get("/api/chat/cards/bl-1/threads", () => HttpResponse.json(threads)),
    http.get(`/api/chat/threads/${THREAD.id}`, () => HttpResponse.json({ thread, items, more: false, rev: 9 })),
    http.get("/api/backlog", () => HttpResponse.json({ items: backlog })),
    http.get("/api/backlog/:id", ({ params }) => {
      const found = backlog.find((entry) => entry.item_id === params.id);
      return found
        ? HttpResponse.json({ item: found, children: [] })
        : HttpResponse.json({ detail: "not found" }, { status: 404 });
    }),
    http.post(`/api/chat/threads/${THREAD.id}/drafts/${DRAFT}/save`, async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      saves.push(body);
      if ("base_rev" in body && body.base_rev !== backlog[0].content_rev) {
        return HttpResponse.json({ detail: "La ficha cambió mientras la revisabas.", item: backlog[0] }, { status: 409 });
      }
      return HttpResponse.json({ item: { ...ITEM, ...body }, noted: true });
    }),
  );
}

function open(path: string) {
  const queryClient = createAppQueryClient({ onUnauthorized: () => undefined });
  queryClient.setDefaultOptions({ queries: { retry: false } });
  const router = createMemoryRouter(
    [
      {
        element: <AppShell />,
        children: [
          { path: "/backlog/:itemId", element: <BacklogView /> },
          { path: "/chat", element: <ChatView /> },
          { path: "/chat/:threadId", element: <ChatView /> },
        ],
      },
    ],
    { initialEntries: [path] },
  );
  const view = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return Object.assign(router, { unmount: view.unmount });
}

const click = (name: string | RegExp) => screen.findByRole("button", { name }).then((el) => userEvent.click(el));

describe("lineDiff", () => {
  const show = (a: string, b: string) => lineDiff(a, b).map(({ type, text }) => type + text);
  it("marks what enters and leaves, in reading order", () => {
    expect(show("a\nb\nc", "a\nx\nc\nd")).toEqual([" a", "-b", "+x", " c", "+d"]);
    expect(show("a", "a")).toEqual([" a"]);
    expect(show("", "a")).toEqual(["-", "+a"]);
  });
  it("rebuilds both texts whatever they are", () => {
    const letters = (seed: number) => Array.from({ length: 30 }, (_, n) => "abcd"[(n * seed + (n % 7) * n) % 4]).join("\n");
    for (let seed = 1; seed < 20; seed += 1) {
      const [a, b] = [letters(seed), letters(seed + 5)];
      const diff = lineDiff(a, b);
      expect(diff.filter((l) => l.type !== "+").map((l) => l.text).join("\n")).toBe(a);
      expect(diff.filter((l) => l.type !== "-").map((l) => l.text).join("\n")).toBe(b);
    }
  });
});

describe("chat and backlog", () => {
  const originals = { EventSource: globalThis.EventSource, ResizeObserver: globalThis.ResizeObserver };
  beforeEach(() => {
    localStorage.clear();
    backlog = [ITEM, PHASE];
    saves = [];
    globalThis.EventSource = QuietEventSource as unknown as typeof EventSource;
    globalThis.ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
    server.use(http.get("/api/tasks", () => HttpResponse.json({ tasks: [] })));
  });
  afterEach(() => Object.assign(globalThis, originals));

  it("asks for a proposal once, even if the first try is not confirmed", async () => {
    serve(talk);
    const asked: { client_id: string; mode: string }[] = [];
    server.use(
      http.post(`/api/chat/threads/${THREAD.id}/drafts`, async ({ request }) => {
        asked.push((await request.json()) as (typeof asked)[number]);
        if (asked.length === 1) return HttpResponse.error();
        return HttpResponse.json(item(4, { kind: "user", body: "Actualizar ficha", client_id: asked[1].client_id, data: { draft: "update" } }), { status: 202 });
      }),
    );
    open(`/chat/${THREAD.id}`);
    await click("Actualizar ficha");
    expect(await screen.findByRole("alert")).toHaveTextContent("No hay conexión");
    await click("Reenviar");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(asked[1]).toEqual(asked[0]);
    expect(asked[0].mode).toBe("update");
  });

  it("offers no card where there is nothing to write one from", async () => {
    serve([talk[0]], { ...FREE, status: "running" });
    open(`/chat/${THREAD.id}`);
    await screen.findByText("Trabajando…");
    expect(screen.queryByRole("button", { name: "Crear ficha" })).toBeNull();
  });

  it("creates what the person reviewed, not what the agent wrote", async () => {
    serve([...talk, proposal({ mode: "create", card: CARD })], FREE);
    open(`/chat/${THREAD.id}`);
    expect(await screen.findByText("Aquí va:")).toBeInTheDocument();
    expect(screen.queryByText(/<<<FICHA/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Actualizar ficha" })).toBeNull();
    await click("Revisar y crear");
    const dialog = within(await screen.findByRole("dialog"));
    const title = dialog.getByLabelText("Título");
    await userEvent.clear(title);
    await userEvent.type(title, "Mi título");
    await userEvent.selectOptions(await dialog.findByLabelText("Fase (opcional)"), await dialog.findByRole("option", { name: "Fase 3" }));
    expect(saves).toEqual([]);
    await userEvent.click(dialog.getByRole("button", { name: "Crear ficha" }));
    await waitFor(() => expect(saves).toEqual([{ ...CARD, title: "Mi título", parent_id: "bl-f" }]));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(localStorage.length).toBe(0);
  });

  it("keeps what was corrected when saving fails or the page is reloaded", async () => {
    serve([...talk, proposal({ mode: "create", card: CARD })], FREE);
    server.use(http.post(`/api/chat/threads/${THREAD.id}/drafts/${DRAFT}/save`, () => HttpResponse.error()));
    const first = open(`/chat/${THREAD.id}`);
    await click("Revisar y crear");
    await userEvent.type(screen.getByLabelText("Resumen"), " corregido");
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Crear ficha" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No hay conexión");
    expect(screen.getByLabelText("Resumen")).toHaveValue("Resumen corregido");
    first.unmount();
    open(`/chat/${THREAD.id}`);
    await click("Revisar y crear");
    expect(screen.getByLabelText("Resumen")).toHaveValue("Resumen corregido");
  });

  it("compares a correction with what a lost answer had already saved", async () => {
    serve([...talk, proposal({ mode: "create", card: CARD })], FREE);
    const made = { ...ITEM, item_id: "bl-9", content_rev: "n1" };
    server.use(
      http.post(`/api/chat/threads/${THREAD.id}/drafts/${DRAFT}/save`, async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        saves.push(body);
        if (body.base_rev === "n1") return HttpResponse.json({ item: { ...made, ...body }, noted: true });
        return HttpResponse.json({ detail: "Esta propuesta ya se guardó como «Cola».", item: made }, { status: 409 });
      }),
    );
    open(`/chat/${THREAD.id}`);
    await click("Revisar y crear");
    await userEvent.type(screen.getByLabelText("Detalles (Markdown)"), "\n- corregido");
    const dialog = within(screen.getByRole("dialog"));
    await waitFor(() => expect(dialog.getByRole("button", { name: "Crear ficha" })).toBeEnabled());
    await userEvent.click(dialog.getByRole("button", { name: "Crear ficha" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("ya se guardó");
    const changes = screen.getByRole("table", { name: "Cambios en la ficha" });
    expect(within(changes).getByText("- corregido")).toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(saves[1]).toMatchObject({ base_rev: "n1", details_md: "- uno\n- dos\n- corregido" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("saves the phase it shows, never one that is gone or not loaded yet", async () => {
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    localStorage.setItem(`kband.chat.review.${"a".repeat(32)}.${DRAFT}`, JSON.stringify({ parent_id: "bl-borrada" }));
    serve([...talk, proposal({ mode: "create", card: CARD })], FREE);
    server.use(
      http.get("/api/backlog", async () => {
        await held;
        return HttpResponse.json({ items: backlog });
      }),
    );
    open(`/chat/${THREAD.id}`);
    await click("Revisar y crear");
    const create = within(screen.getByRole("dialog")).getByRole("button", { name: "Crear ficha" });
    expect(create).toBeDisabled();
    release();
    await waitFor(() => expect(create).toBeEnabled());
    expect(screen.getByLabelText("Fase (opcional)")).toHaveValue("");
    await userEvent.click(create);
    await waitFor(() => expect(saves.map((save) => save.parent_id)).toEqual([null]));
  });

  it("suggests the phase of the item the thread is about, and lets it be removed", async () => {
    backlog = [{ ...ITEM, parent_id: "bl-f" }, PHASE];
    serve([...talk, proposal({ mode: "create", card: CARD })]);
    open(`/chat/${THREAD.id}`);
    await click("Revisar y crear");
    await waitFor(() => expect(screen.getByLabelText("Fase (opcional)")).toHaveValue("bl-f"));
    await userEvent.selectOptions(screen.getByLabelText("Fase (opcional)"), "");
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Crear ficha" }));
    await waitFor(() => expect(saves.map((save) => save.parent_id)).toEqual([null]));
  });

  it("says when the phases could not be read", async () => {
    serve([...talk, proposal({ mode: "create", card: CARD })], FREE);
    server.use(http.get("/api/backlog", () => HttpResponse.json({ detail: "caído" }, { status: 500 })));
    open(`/chat/${THREAD.id}`);
    await click("Revisar y crear");
    expect(await screen.findByText("No se pudieron cargar las fases.")).toBeInTheDocument();
  });

  const update = { mode: "update", item_id: "bl-1", base_rev: "r1", card: { ...CARD, details_md: "- uno\n- tres" } } as const;

  it("shows what an update changes before saving it", async () => {
    serve([...talk, proposal(update)]);
    open(`/chat/${THREAD.id}`);
    await click("Revisar cambios");
    const changes = await screen.findByRole("table", { name: "Cambios en la ficha" });
    expect(within(changes).getAllByRole("row").map((row) => row.textContent)).toEqual(
      expect.arrayContaining(["−- dos", "+- tres"]),
    );
    expect(screen.queryByText(/cambió después/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(saves).toEqual([{ ...update.card, base_rev: "r1" }]));
  });

  it("compares again when the card changed meanwhile, and saves only after that", async () => {
    serve([...talk, proposal(update)]);
    open(`/chat/${THREAD.id}`);
    await click("Revisar cambios");
    await screen.findByRole("table", { name: "Cambios en la ficha" });
    backlog = [{ ...ITEM, details_md: "- uno\n- de otra pantalla", content_rev: "r2" }, PHASE];
    await userEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("cambió");
    expect(await screen.findByText("- de otra pantalla")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    await waitFor(() => expect(saves.map((save) => save.base_rev)).toEqual(["r1", "r2"]));
  });

  it("warns when the item is no longer the one the proposal started from", async () => {
    backlog = [{ ...ITEM, details_md: "- otra cosa", content_rev: "r2" }, PHASE];
    serve([...talk, proposal(update)]);
    open(`/chat/${THREAD.id}`);
    await click("Revisar cambios");
    expect(await screen.findByText(/cambió después de esta propuesta/)).toBeInTheDocument();
  });

  it("says when only the note in the thread is missing, and completes it", async () => {
    serve([...talk, proposal(update)]);
    const after = { ...ITEM, details_md: "- uno\n- mía", content_rev: "r2" };
    server.use(
      http.post(`/api/chat/threads/${THREAD.id}/drafts/${DRAFT}/save`, async ({ request }) => {
        saves.push((await request.json()) as Record<string, unknown>);
        backlog = [after, PHASE];
        return HttpResponse.json({ item: after, noted: saves.length > 1 });
      }),
    );
    open(`/chat/${THREAD.id}`);
    await click("Revisar cambios");
    await userEvent.click(within(screen.getByRole("dialog")).getByText("Editar"));
    const details = screen.getByLabelText("Detalles (Markdown)");
    await userEvent.clear(details);
    await userEvent.type(details, "- uno\n- mía");
    await userEvent.type(screen.getByLabelText("Título"), " "); // Phones add it; the server drops it.
    await userEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("La ficha está guardada");
    // Closing and coming back never offers to undo what was just saved.
    await userEvent.click(within(screen.getByRole("dialog")).getByText("Cerrar"));
    await click("Revisar cambios");
    expect(await screen.findByRole("alert")).toHaveTextContent("La ficha está guardada");
    expect(screen.queryByRole("table", { name: "Cambios en la ficha" })).toBeNull();
    await click("Reintentar");
    await waitFor(() => expect(saves.map((save) => save.base_rev)).toEqual(["r1", "r2"]));
    expect(saves[1].details_md).toBe("- uno\n- mía");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("keeps the corrections of each proposal apart", async () => {
    const second = { ...proposal({ mode: "create", card: { ...CARD, title: "Segunda" } }), id: "e".repeat(32), pos: 7 };
    serve([...talk, proposal({ mode: "create", card: CARD }), second], FREE);
    open(`/chat/${THREAD.id}`);
    const buttons = await screen.findAllByRole("button", { name: "Revisar y crear" });
    await userEvent.click(buttons[0]);
    await userEvent.type(screen.getByLabelText("Título"), " mía");
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancelar" }));
    await userEvent.click(buttons[1]);
    expect(screen.getByLabelText("Título")).toHaveValue("Segunda");
  });

  it("shows what the agent says after the proposal", async () => {
    const body = "Aquí va:\n\n<<<FICHA\nTítulo: Cola\nFICHA>>>\n\nOjo: he quitado el apartado B.";
    serve([...talk, { ...proposal(update), body }]);
    open(`/chat/${THREAD.id}`);
    expect(await screen.findByText("Ojo: he quitado el apartado B.")).toBeInTheDocument();
    expect(screen.queryByText(/FICHA>>>/)).toBeNull();
  });

  it("does not offer to save a proposal that changes nothing", async () => {
    serve([...talk, proposal({ ...update, card: CARD })]);
    open(`/chat/${THREAD.id}`);
    await click("Revisar cambios");
    expect(await screen.findByText(/no cambia nada/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Guardar cambios" })).toBeDisabled();
  });

  it("links a saved proposal and stops offering it", async () => {
    serve([...talk, proposal({ mode: "create", card: CARD, saved: { item_id: "bl-9", title: "Guardada" } })], FREE);
    open(`/chat/${THREAD.id}`);
    expect(await screen.findByRole("link", { name: "Guardada" })).toHaveAttribute("href", "/backlog/bl-9");
    expect(screen.queryByRole("button", { name: "Revisar y crear" })).toBeNull();
  });

  it("says when the agent wrote no card and asks again for one", async () => {
    const asked: unknown[] = [];
    serve([
      ...talk,
      item(4, { kind: "user", body: "Crear ficha", data: { draft: "create" } }),
      item(5, { kind: "draft", body: "No sé.", data: { mode: "create" } }),
      item(6, { kind: "end", data: { reason: "end_turn", draft: "missing" } }),
    ], FREE);
    server.use(
      http.post(`/api/chat/threads/${THREAD.id}/drafts`, async ({ request }) => {
        asked.push(((await request.json()) as { mode: string }).mode);
        return HttpResponse.json({ detail: "Otro chat está respondiendo." }, { status: 429 });
      }),
    );
    open(`/chat/${THREAD.id}`);
    expect(await screen.findByText(/no ha escrito una ficha completa/)).toBeInTheDocument();
    await click("Pedirla otra vez");
    await waitFor(() => expect(asked).toEqual(["create"]));
  });

  it("shows the card a thread is about, and goes on without it if it was deleted", async () => {
    serve(talk);
    const first = open(`/chat/${THREAD.id}`);
    expect(await screen.findByRole("link", { name: /Cola.*Abierta/ })).toHaveAttribute("href", "/backlog/bl-1");
    first.unmount();
    backlog = [];
    open(`/chat/${THREAD.id}`);
    expect(await screen.findByText(/ya no existe/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Actualizar ficha" })).toBeNull();
    expect(screen.getByRole("textbox", { name: "Mensaje" })).toBeEnabled();
  });

  it("starts a thread about a card with one tap, once", async () => {
    serve(talk);
    const bodies: Record<string, string>[] = [];
    server.use(
      http.post("/api/chat/cards/bl-1/threads", async ({ request }) => {
        bodies.push((await request.json()) as Record<string, string>);
        return bodies.length === 1 ? HttpResponse.error() : HttpResponse.json(THREAD, { status: 201 });
      }),
    );
    const router = open("/chat/nuevo?ficha=bl-1");
    await screen.findByRole("link", { name: /Cola.*Abierta/ });
    await userEvent.click(await screen.findByRole("button", { name: "Enviar" }));
    await screen.findByRole("alert");
    await userEvent.click(screen.getByRole("button", { name: "Enviar" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/chat/${THREAD.id}`));
    expect(bodies[1]).toEqual(bodies[0]);
    expect(bodies[0].text).toContain("ficha");
    expect(localStorage.length).toBe(0);
  });

  it("explains when the chat cannot read the repository of a card", async () => {
    backlog = [{ ...ITEM, repo_alias: "otro" }];
    serve(talk);
    open("/chat/nuevo?ficha=bl-1");
    expect(await screen.findByText(/no tiene acceso al repositorio/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Mensaje" })).toBeNull();
  });

  it("goes from a card to its last thread, and can start another", async () => {
    const older = { ...THREAD, id: "b".repeat(32), title: "Anterior" };
    serve(talk, THREAD, [THREAD, older]);
    open("/backlog/bl-1");
    expect(await screen.findByRole("link", { name: "Seguir en el chat" })).toHaveAttribute("href", `/chat/${THREAD.id}`);
    expect(screen.getByRole("link", { name: "Empezar otra" })).toHaveAttribute("href", "/chat/nuevo?ficha=bl-1");
    expect(within(screen.getByRole("list", { name: "Conversaciones" })).getAllByRole("link")).toHaveLength(2);
  });

  it("offers to discuss a card that has no thread yet", async () => {
    serve(talk, THREAD, []);
    open("/backlog/bl-1");
    expect(await screen.findByRole("link", { name: "Discutir en el chat" })).toHaveAttribute("href", "/chat/nuevo?ficha=bl-1");
  });

  it("a card works the same without chat, or with the chat down", async () => {
    serve(talk);
    server.use(http.get("/api/chat/status", () => HttpResponse.json({ enabled: false })));
    const first = open("/backlog/bl-1");
    expect(await screen.findByRole("button", { name: "Discutir en Discovery" })).toBeInTheDocument();
    expect(screen.queryByText(/en el chat/)).toBeNull();
    first.unmount();
    serve(talk);
    server.use(http.get("/api/chat/cards/bl-1/threads", () => HttpResponse.json({ detail: "El chat no está disponible." }, { status: 503 })));
    open("/backlog/bl-1");
    expect(await screen.findByRole("button", { name: "Editar" })).toBeEnabled();
    expect(await screen.findByRole("link", { name: "Discutir en el chat" })).toBeInTheDocument();
  });

  it("sees a proposal saved from another screen", async () => {
    serve([...talk, proposal({ mode: "create", card: CARD })], FREE);
    open(`/chat/${THREAD.id}`);
    await screen.findByRole("button", { name: "Revisar y crear" });
    const saved = { ...proposal({ mode: "create", card: CARD, saved: { item_id: "bl-9", title: "Guardada" } }), rev: 20 };
    act(() => {
      QuietEventSource.last.listeners.get("item")?.(new MessageEvent("item", { data: JSON.stringify(saved), lastEventId: "20" }));
    });
    expect(await screen.findByRole("link", { name: "Guardada" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Revisar/ })).toBeNull();
  });

  it("keeps a correction that was pending when the proposal was saved from another screen", async () => {
    // Kept by the version before, which did not write the thread.
    localStorage.setItem(`kband.chat.review.${DRAFT}`, JSON.stringify({ details_md: "- uno\n- mía" }));
    serve([...talk, proposal({ mode: "create", card: CARD, saved: { item_id: "bl-1", title: "Cola" } })], FREE);
    const first = open(`/chat/${THREAD.id}`);
    await click("Revisar corrección");
    const changes = await screen.findByRole("table", { name: "Cambios en la ficha" });
    expect(within(changes).getByText("- mía")).toBeInTheDocument();
    await click("Cerrar"); // Closing keeps it…
    await click("Revisar corrección");
    await click("Guardar cambios");
    await waitFor(() => expect(saves).toEqual([{ ...CARD, details_md: "- uno\n- mía", base_rev: "r1" }]));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Revisar corrección" })).toBeNull());
    first.unmount();
    localStorage.setItem(`kband.chat.review.${"a".repeat(32)}.${DRAFT}`, JSON.stringify({ details_md: "- otra" }));
    open(`/chat/${THREAD.id}`);
    await click("Revisar corrección");
    await click("Descartar"); // …and it can be dropped on purpose.
    await waitFor(() => expect(screen.queryByRole("button", { name: "Revisar corrección" })).toBeNull());
    expect(localStorage.length).toBe(0);
  });

  it("shows the whole answer when it held two items and none can be saved", async () => {
    const two = "<<<FICHA\nTítulo: Primera\nFICHA>>>\n\nMejor:\n\n<<<FICHA\nTítulo: Segunda\nFICHA>>>";
    serve([...talk, { ...proposal({ mode: "create" }), body: two }], FREE);
    open(`/chat/${THREAD.id}`);
    expect(await screen.findByText(/Título: Segunda/)).toBeInTheDocument();
    expect(screen.getByText(/Título: Primera/)).toBeInTheDocument();
    expect(screen.queryByText(/FICHA/)).toBeNull();
  });

  it("never brings back a deleted item by retrying its note", async () => {
    localStorage.setItem(`kband.chat.review.${"a".repeat(32)}.${DRAFT}`, JSON.stringify({ unnoted: "n1" }));
    serve([...talk, proposal({ mode: "create", card: CARD })], FREE);
    server.use(
      http.post(`/api/chat/threads/${THREAD.id}/drafts/${DRAFT}/save`, async ({ request }) => {
        saves.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ detail: "La ficha ya no existe." }, { status: 404 });
      }),
    );
    open(`/chat/${THREAD.id}`);
    await click("Revisar y crear");
    await waitFor(() => expect(screen.getByRole("button", { name: "Reintentar" })).toBeEnabled());
    await click("Reintentar");
    expect(await screen.findByText("La ficha ya no existe.")).toBeInTheDocument();
    expect(saves[0]).toMatchObject({ base_rev: "n1" });
    // Creating it again is now an open decision of the person.
    expect(within(screen.getByRole("dialog")).getByRole("button", { name: "Crear ficha" })).toBeEnabled();
  });

  it("waits to know the phase to suggest before creating", async () => {
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    backlog = [{ ...ITEM, parent_id: "bl-f" }, PHASE];
    serve([...talk, proposal({ mode: "create", card: CARD })]);
    server.use(
      http.get("/api/backlog/:id", async () => {
        await held;
        return HttpResponse.json({ item: backlog[0], children: [] });
      }),
    );
    open(`/chat/${THREAD.id}`);
    await click("Revisar y crear");
    await screen.findByRole("option", { name: "Fase 3" });
    const create = within(screen.getByRole("dialog")).getByRole("button", { name: "Crear ficha" });
    expect(create).toBeDisabled();
    release();
    await waitFor(() => expect(create).toBeEnabled());
    expect(screen.getByLabelText("Fase (opcional)")).toHaveValue("bl-f");
  });

  it("keeps the lines of a long summary while it is edited", async () => {
    serve([...talk, proposal({ mode: "create", card: { ...CARD, summary: "Una.\nDos" } })], FREE);
    open(`/chat/${THREAD.id}`);
    await click("Revisar y crear");
    await userEvent.type(screen.getByLabelText("Resumen"), "!");
    expect(screen.getByLabelText("Resumen")).toHaveValue("Una.\nDos!");
  });
});
