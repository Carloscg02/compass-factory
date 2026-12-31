import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { ChatView } from "@/features/chat/ChatView";
import type { ChatThread } from "@/features/chat/types";
import { AppShell } from "@/shell/AppShell";
import { server } from "./msw/server";

const thread = (letter: string, title: string, repo = "demo"): ChatThread => ({
  id: letter.repeat(32), title, agent: "opencode", repo, status: "idle", rev: 4,
  updated_at: Date.now() / 1000, about: null,
});
const ONE = `/api/chat/threads/${"a".repeat(32)}`;

class FakeEventSource {
  static last: FakeEventSource;
  readyState = 1;
  closed = false;
  listeners = new Map<string, (event: Event) => void>();
  constructor() {
    FakeEventSource.last = this;
  }
  addEventListener(type: string, listener: (event: Event) => void) {
    this.listeners.set(type, listener);
  }
  removeEventListener() {}
  close() {
    this.closed = true;
  }
  emit(type: string, data: unknown = {}) {
    act(() => this.listeners.get(type)?.(new MessageEvent(type, { data: JSON.stringify(data) })));
  }
}

let threads: ChatThread[];
let searches: string[];

function open(path: string) {
  const queryClient = createAppQueryClient({ onUnauthorized: () => undefined });
  queryClient.setDefaultOptions({ queries: { retry: false } });
  const router = createMemoryRouter(
    [{ element: <AppShell />, children: [{ path: "/chat", element: <ChatView /> }, { path: "/chat/:threadId", element: <ChatView /> }] }],
    { initialEntries: [path] },
  );
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

const options = async () => userEvent.click(await screen.findByRole("button", { name: "Opciones del hilo" }));
const click = (name: string) => userEvent.click(screen.getByRole("button", { name }));

describe("managing threads", () => {
  const originals = { EventSource: globalThis.EventSource, ResizeObserver: globalThis.ResizeObserver };
  beforeEach(() => {
    localStorage.clear();
    threads = [thread("a", "Uno"), thread("b", "Dos")];
    searches = [];
    globalThis.EventSource = FakeEventSource as unknown as typeof EventSource;
    globalThis.ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
    server.use(
      http.get("/api/tasks", () => HttpResponse.json({ tasks: [] })),
      http.get("/api/chat/status", () => HttpResponse.json({ enabled: true })),
      http.get("/api/chat/threads", () => HttpResponse.json(threads)),
      http.get(ONE, () => {
        const found = threads.find((item) => item.id.startsWith("a"));
        return found
          ? HttpResponse.json({ thread: found, items: [], more: false, rev: 4 })
          : HttpResponse.json({ detail: "Este hilo no existe." }, { status: 404 });
      }),
      http.patch(ONE, async ({ request }) => {
        const { title } = (await request.json()) as { title: string };
        threads = threads.map((item) => (item.id.startsWith("a") ? { ...item, title } : item));
        return HttpResponse.json(threads[0]);
      }),
      http.delete(ONE, () => {
        threads = threads.filter((item) => !item.id.startsWith("a"));
        return new HttpResponse(null, { status: 204 });
      }),
      http.post("/api/chat/search", async ({ request }) => {
        const { text } = (await request.json()) as { text: string };
        searches.push(text);
        return HttpResponse.json(text === "pagos" ? [{ ...threads[1], match: ["la de ", "pagos", " de ayer"] }] : []);
      }),
    );
  });
  afterEach(() => Object.assign(globalThis, originals));

  it("finds threads by what was said, asking once for what was typed", async () => {
    open("/chat");
    const field = await screen.findByRole("searchbox", { name: "Buscar en los hilos" });
    await userEvent.type(field, "pagos");
    const results = await screen.findByRole("list", { name: "Resultados" });
    expect(within(results).getAllByRole("link")).toHaveLength(1);
    expect(within(results).getByText("pagos").tagName).toBe("MARK");
    expect(searches).toEqual(["pagos"]);
    await userEvent.clear(field);
    let answer = () => {};
    server.use(
      http.post("/api/chat/search", async () => {
        await new Promise<void>((resolve) => (answer = resolve));
        return HttpResponse.json([]);
      }),
    );
    await userEvent.type(field, "nada");
    // What is on screen belongs to another search, and it says so.
    expect(await screen.findByText("Buscando")).toBeInTheDocument();
    await waitFor(() => {
      answer();
      expect(screen.queryByText("Sin resultados")).toBeVisible();
    });
    expect(await screen.findByText("Sin resultados")).toBeVisible();
    await click("Borrar la búsqueda");
    expect(field).toHaveFocus();
    expect(within(await screen.findByRole("list", { name: "Hilos" })).getAllByRole("link")).toHaveLength(2);
  });

  it("filters threads by project and returns to all of them", async () => {
    threads = [
      thread("a", "Uno", "demo"),
      thread("b", "Dos", "pagos"),
      thread("c", "Tres", "pagos"),
      thread("d", "Sin proyecto", ""),
    ];
    open("/chat");
    const list = await screen.findByRole("list", { name: "Hilos" });
    expect(within(list).getAllByRole("link")).toHaveLength(4);
    const selector = screen.getByRole("combobox", { name: "Proyecto" });
    expect(selector).toHaveValue("");
    expect(within(selector).getAllByRole("option").map((option) => option.textContent)).toEqual([
      "Todos los proyectos",
      "demo",
      "pagos",
    ]);
    expect(within(selector).queryByRole("option", { name: "General" })).toBeNull();

    await userEvent.selectOptions(selector, "pagos");
    const filtered = screen.getByRole("list", { name: "Hilos" });
    expect(within(filtered).getAllByRole("link")).toHaveLength(2);
    expect(within(filtered).getByRole("link", { name: /Dos/ })).toBeInTheDocument();
    expect(within(filtered).getByRole("link", { name: /Tres/ })).toBeInTheDocument();
    expect(within(filtered).queryByRole("link", { name: /Uno/ })).toBeNull();
    expect(within(filtered).queryByRole("link", { name: /Sin proyecto/ })).toBeNull();

    await userEvent.selectOptions(selector, "");
    expect(within(screen.getByRole("list", { name: "Hilos" })).getAllByRole("link")).toHaveLength(4);
  });

  it("filters search results by the chosen project", async () => {
    threads = [
      thread("a", "Uno", "demo"),
      thread("b", "Dos", "pagos"),
      thread("c", "Sin proyecto", ""),
    ];
    server.use(
      http.post("/api/chat/search", () =>
        HttpResponse.json([
          { ...threads[0], match: ["la de ", "pagos", " de ayer"] },
          { ...threads[1], match: ["la de ", "pagos", " de ayer"] },
        ]),
      ),
    );
    open("/chat");
    const selector = await screen.findByRole("combobox", { name: "Proyecto" });
    await userEvent.selectOptions(selector, "pagos");
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar en los hilos" }), "pagos");
    const results = await screen.findByRole("list", { name: "Resultados" });
    expect(within(results).getAllByRole("link")).toHaveLength(1);
    expect(within(results).getByRole("link", { name: /Dos/ })).toBeInTheDocument();

    await userEvent.selectOptions(selector, "demo");
    expect(within(screen.getByRole("list", { name: "Resultados" })).getByRole("link", { name: /Uno/ })).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Resultados" })).queryByRole("link", { name: /Dos/ })).toBeNull();
  });

  it("keeps the search and resets a project only when its last thread disappears", async () => {
    const demo = thread("a", "Uno", "demo");
    const pagos = thread("b", "Dos", "pagos");
    const other = thread("c", "Tres", "otro");
    threads = [demo, pagos];
    server.use(
      http.post("/api/chat/search", () => HttpResponse.json([
        { ...demo, match: ["la de ", "pagos", " de ayer"] },
        { ...pagos, match: ["la de ", "pagos", " de ayer"] },
      ])),
      http.post(`${ONE}/seen`, () => new HttpResponse(null, { status: 204 })),
      http.get("/api/chat/meta", () => HttpResponse.json({ agents: [], repos: [] })),
    );

    open(`/chat/${demo.id}`);
    const selector = await screen.findByRole("combobox", { name: "Proyecto" });
    const field = screen.getByRole("searchbox", { name: "Buscar en los hilos" });
    const results = () => within(screen.getByRole("list", { name: "Resultados" }));
    await userEvent.selectOptions(selector, "pagos");
    await userEvent.type(field, "pagos");
    await screen.findByRole("list", { name: "Resultados" });
    expect(results().getByRole("link", { name: /Dos/ })).toBeVisible();
    expect(results().queryByRole("link", { name: /Uno/ })).toBeNull();

    // Events of the same frame count as one: each has to be on the screen before the next.
    const stop = () => screen.queryByRole("button", { name: "Detener" });
    threads = [demo, pagos, other];
    FakeEventSource.last.emit("thread", { ...demo, status: "running" });
    await waitFor(() => expect(stop()).not.toBeNull());
    await within(selector).findByRole("option", { name: "otro" });
    expect(selector).toHaveValue("pagos");

    threads = [demo, other];
    FakeEventSource.last.emit("thread", demo);
    await waitFor(() => expect(stop()).toBeNull());
    await waitFor(() => expect(within(selector).queryByRole("option", { name: "pagos" })).toBeNull());
    expect(selector).toHaveValue("");
    expect(field).toHaveValue("pagos");
    expect(results().getByRole("link", { name: /Uno/ })).toBeVisible();

    threads = [demo, pagos, other];
    FakeEventSource.last.emit("thread", { ...demo, status: "running" });
    await within(selector).findByRole("option", { name: "pagos" });
    expect(selector).toHaveValue("");
    expect(results().getByRole("link", { name: /Uno/ })).toBeVisible();
    expect(results().getByRole("link", { name: /Dos/ })).toBeVisible();
  });

  it("offers no search where there is nothing to look in", async () => {
    threads = [];
    open("/chat");
    expect(await screen.findByText("Aún no hay hilos")).toBeVisible();
    expect(screen.queryByRole("searchbox")).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Proyecto" })).toBeNull();
  });

  it("renames, and says why when it could not", async () => {
    open(`/chat/${"a".repeat(32)}`);
    await options();
    const field = screen.getByRole("textbox", { name: "Nombre" });
    await userEvent.clear(field);
    expect(screen.getByRole("button", { name: "Guardar" })).toBeDisabled();
    await userEvent.type(field, " Migración ");
    server.use(http.patch(ONE, () => HttpResponse.error(), { once: true }));
    await click("Guardar");
    expect(await screen.findByRole("alert")).toHaveTextContent("No hay conexión");
    await click("Guardar");
    expect(await screen.findByRole("heading", { level: 1, name: "Migración" })).toBeVisible();
    expect(screen.queryByRole("textbox", { name: "Nombre" })).toBeNull();
    expect(await screen.findByRole("link", { name: /Migración/ })).toBeInTheDocument();
  });

  it("deletes only after confirming, with what was kept here", async () => {
    localStorage.setItem(`kband.chat.draft.${"a".repeat(32)}`, "a medias");
    localStorage.setItem(`kband.chat.outgoing.${"a".repeat(32)}`, "{}");
    localStorage.setItem(`kband.chat.review.${"a".repeat(32)}.${"d".repeat(32)}`, "{}");
    const router = open(`/chat/${"a".repeat(32)}`);
    await options();
    await click("Borrar hilo");
    expect(screen.getByText(/No se puede deshacer/)).toBeVisible();
    await click("Cancelar");
    expect(threads).toHaveLength(2);
    await click("Borrar hilo");
    server.use(http.delete(ONE, () => HttpResponse.json({ detail: "Está respondiendo." }, { status: 409 }), { once: true }));
    await click("Borrar");
    expect(await screen.findByRole("alert")).toHaveTextContent("Está respondiendo.");
    await click("Borrar");
    await waitFor(() => expect(router.state.location.pathname).toBe("/chat"));
    await waitFor(() => expect(screen.queryByRole("link", { name: /^Uno/ })).toBeNull());
    expect(localStorage).toHaveLength(0);
  });

  it("counts a thread that is already gone as deleted", async () => {
    const router = open(`/chat/${"a".repeat(32)}`);
    await options();
    await click("Borrar hilo");
    server.use(http.delete(ONE, () => HttpResponse.json({ detail: "Este hilo no existe." }, { status: 404 })));
    await click("Borrar");
    await waitFor(() => expect(router.state.location.pathname).toBe("/chat"));
  });

  it("does not delete while it answers", async () => {
    threads = [{ ...threads[0], status: "running" }];
    open(`/chat/${"a".repeat(32)}`);
    await options();
    await click("Borrar hilo");
    expect(screen.getByRole("button", { name: "Borrar" })).toBeDisabled();
    expect(screen.getByText(/detén la respuesta/)).toBeVisible();
  });

  it("does not carry the options of a thread to the next one", async () => {
    server.use(
      http.get(`/api/chat/threads/${"b".repeat(32)}`, () =>
        HttpResponse.json({ thread: threads[1], items: [], more: false, rev: 4 }),
      ),
    );
    const router = open(`/chat/${"a".repeat(32)}`);
    await options();
    await act(() => router.navigate("/chat"));
    await act(() => router.navigate(`/chat/${"b".repeat(32)}`));
    await screen.findByRole("button", { name: "Opciones del hilo" });
    expect(screen.queryByRole("textbox", { name: "Nombre" })).toBeNull();
  });

  it("does not undo a name given on another screen", async () => {
    open(`/chat/${"a".repeat(32)}`);
    await options();
    await waitFor(() => expect(FakeEventSource.last).toBeDefined());
    threads = [{ ...threads[0], title: "De otra pantalla" }, threads[1]];
    FakeEventSource.last.emit("thread", threads[0]);
    expect(await screen.findByRole("heading", { level: 1, name: "De otra pantalla" })).toBeInTheDocument();
    await click("Guardar");
    expect(threads[0].title).toBe("De otra pantalla");
  });

  it("says so when the address is of a thread that does not exist", async () => {
    threads = threads.slice(1);
    open(`/chat/${"a".repeat(32)}`);
    expect(await screen.findByText("Este hilo ya no existe")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Seguir en un hilo nuevo" })).toBeNull();
  });

  it("stops waiting for a thread deleted on another screen, and keeps what was being written", async () => {
    open(`/chat/${"a".repeat(32)}`);
    await userEvent.type(await screen.findByRole("textbox", { name: "Mensaje" }), "a medias");
    localStorage.setItem("kband.chat.draft.new", "de antes");
    await waitFor(() => expect(FakeEventSource.last).toBeDefined());
    const source = FakeEventSource.last;
    source.emit("deleted");
    expect(await screen.findByText("Este hilo ya no existe")).toBeVisible();
    expect(screen.queryByRole("textbox", { name: "Mensaje" })).toBeNull();
    expect(source.closed).toBe(true);
    expect(screen.queryByRole("button", { name: "Opciones del hilo" })).toBeNull();
    server.use(http.get("/api/chat/meta", () => HttpResponse.json({ agents: [{ name: "opencode", label: "opencode" }], repos: ["demo"] })));
    await userEvent.click(screen.getByRole("link", { name: "Seguir en un hilo nuevo" }));
    expect(await screen.findByDisplayValue(/de antes\s+a medias/)).toBeVisible();
    expect(Object.keys(localStorage).join()).not.toContain("a".repeat(32));
  });

  it("finds out by itself while it cannot connect", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    open(`/chat/${"a".repeat(32)}`);
    await screen.findByRole("button", { name: "Opciones del hilo" });
    threads = threads.slice(1);
    FakeEventSource.last.emit("error");
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(await screen.findByText("Este hilo ya no existe")).toBeVisible();
    vi.useRealTimers();
  });

  it("finds out on return that it was deleted while asleep", async () => {
    open(`/chat/${"a".repeat(32)}`);
    await screen.findByRole("button", { name: "Opciones del hilo" });
    threads = threads.slice(1);
    act(() => void document.dispatchEvent(new Event("visibilitychange")));
    expect(await screen.findByText("Este hilo ya no existe")).toBeVisible();
  });
});
