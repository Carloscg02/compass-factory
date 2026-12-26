import { QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { ChatView } from "@/features/chat/ChatView";
import { ThreadStore } from "@/features/chat/threadStore";
import type { ChatItem, ChatThread } from "@/features/chat/types";
import { AppShell } from "@/shell/AppShell";
import { server } from "./msw/server";

const THREAD: ChatThread = {
  id: "a".repeat(32), title: "¿Dónde está la cola?", agent: "opencode", repo: "demo",
  status: "idle", rev: 4, updated_at: Date.now() / 1000, about: null,
};
const item = (pos: number, fields: Partial<ChatItem>): ChatItem => ({
  id: `item-${pos}`, pos, rev: pos, kind: "text", body: "", status: "done", client_id: null, thread_id: "a".repeat(32), data: {}, ...fields,
});
const TURN = [
  item(1, { kind: "user", body: "¿Dónde está la cola?" }),
  item(2, { body: "En **worker**." }),
  item(3, { kind: "end", data: { reason: "end_turn", secs: 1.5 } }),
];

class FakeEventSource {
  static last: FakeEventSource;
  readyState = 1;
  private readonly listeners = new Map<string, (event: MessageEvent) => void>();
  readonly url: string;
  constructor(url: string) {
    this.url = url;
    FakeEventSource.last = this;
  }
  addEventListener(type: string, listener: (event: MessageEvent) => void) {
    this.listeners.set(type, listener);
  }
  removeEventListener() {}
  close() {
    this.readyState = 2;
  }
  emit(type: string, data: unknown = {}, id = "") {
    this.listeners.get(type)?.(new MessageEvent(type, { data: JSON.stringify(data), lastEventId: id }));
  }
}

function open(path: string, onUnauthorized = vi.fn()) {
  const queryClient = createAppQueryClient({ onUnauthorized });
  queryClient.setDefaultOptions({ queries: { retry: false } });
  const router = createMemoryRouter(
    [
      {
        element: <AppShell />,
        children: [
          { path: "/", element: <h1>Inicio</h1> },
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

function serveChat(items: ChatItem[] = TURN, thread = THREAD) {
  server.use(
    http.get("/api/chat/status", () => HttpResponse.json({ enabled: true })),
    http.get("/api/chat/meta", () =>
      HttpResponse.json({ agents: [{ name: "opencode", label: "opencode" }], repos: ["demo", "otro"] }),
    ),
    http.get("/api/chat/threads", () => HttpResponse.json([thread])),
    http.get(`/api/chat/threads/${THREAD.id}`, () =>
      HttpResponse.json({ thread, items, more: false, rev: 4 }),
    ),
  );
}

const field = () => screen.findByRole("textbox", { name: "Mensaje" });
const sendButton = () => screen.getByRole("button", { name: "Enviar" });

describe("chat", () => {
  const originals = { EventSource: globalThis.EventSource, ResizeObserver: globalThis.ResizeObserver };

  beforeEach(() => {
    localStorage.clear();
    globalThis.EventSource = FakeEventSource as unknown as typeof EventSource;
    globalThis.ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
    server.use(http.get("/api/tasks", () => HttpResponse.json({ tasks: [] })));
  });
  afterEach(() => Object.assign(globalThis, originals));

  it("is not offered by a server without chat", async () => {
    const asked = vi.fn();
    server.use(
      http.get("/api/chat/status", () => {
        asked();
        return HttpResponse.json({ enabled: false });
      }),
    );
    open("/");
    await waitFor(() => expect(asked).toHaveBeenCalled());
    expect(screen.queryByRole("link", { name: "Chat" })).toBeNull();
    expect(screen.getAllByRole("link", { name: "Backlog" })).toHaveLength(2);
  });

  it("explains itself when opened on a server without chat", async () => {
    open("/chat");
    expect(await screen.findByText("El chat no está activado")).toBeInTheDocument();
  });

  it("lists threads, and shows its error with a way to retry", async () => {
    serveChat();
    server.use(
      http.get("/api/chat/threads", () => HttpResponse.json({ detail: "El chat no está disponible" }, { status: 503 }), {
        once: true,
      }),
    );
    open("/chat");
    expect(await screen.findByText("El chat no está disponible")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    const list = await screen.findByRole("list", { name: "Hilos" });
    expect(within(list).getByRole("link")).toHaveAttribute("href", `/chat/${THREAD.id}`);
    expect(screen.getAllByRole("link", { name: "Chat" })).toHaveLength(2);
  });

  it("paints what arrives live and catches up from its last revision", async () => {
    serveChat([TURN[0]], { ...THREAD, status: "running" });
    open(`/chat/${THREAD.id}`);
    await screen.findByText("¿Dónde está la cola?", { selector: '[data-role="user"]' });
    const source = FakeEventSource.last;
    expect(source.url).toContain("since=4");
    act(() => {
      source.emit("open");
      source.emit("item", item(2, { rev: 5, status: "open" }), "5");
      source.emit("delta", { id: "item-2", offset: 0, text: "En el ", rev: 6 }, "6");
      source.emit("delta", { id: "item-2", offset: 6, text: "worker", rev: 7 }, "7");
    });
    expect(await screen.findByText("En el worker")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Detener" })).toBeInTheDocument();
    act(() => {
      window.dispatchEvent(new Event("pageshow"));
    });
    expect(FakeEventSource.last).not.toBe(source);
    expect(FakeEventSource.last.url).toContain("since=7");
  });

  it("never turns what was pressed to send into stopping the answer", async () => {
    serveChat(TURN);
    open(`/chat/${THREAD.id}`);
    await userEvent.type(await screen.findByRole("textbox", { name: "Mensaje" }), "otra cosa");
    const pressed = screen.getByRole("button", { name: "Enviar" });
    act(() => FakeEventSource.last.emit("thread", { ...THREAD, status: "running", rev: 9 }, "9"));
    expect(await screen.findByRole("button", { name: "Detener" })).not.toBe(pressed);
    expect(pressed).not.toBeInTheDocument();
  });

  it("keeps a failed message and resends it with the same id", async () => {
    serveChat();
    const ids: string[] = [];
    server.use(
      http.post(`/api/chat/threads/${THREAD.id}/messages`, async ({ request }) => {
        const body = (await request.json()) as { client_id: string; text: string };
        ids.push(body.client_id);
        if (ids.length === 1) return HttpResponse.json({ detail: "Otro chat está respondiendo." }, { status: 429 });
        return HttpResponse.json(item(4, { kind: "user", body: body.text, client_id: body.client_id }), { status: 202 });
      }),
    );
    open(`/chat/${THREAD.id}`);
    await screen.findByText(/^Listo/);
    await userEvent.type(await field(), "¿Y los límites?");
    await userEvent.click(sendButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("Otro chat está respondiendo.");
    await userEvent.click(screen.getByRole("button", { name: "Reenviar" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(screen.getAllByText("¿Y los límites?")).toHaveLength(1);
    expect(ids[1]).toBe(ids[0]);
  });

  it("starts a thread once even if the first try fails, without losing the text", async () => {
    serveChat();
    const bodies: { client_id: string; repo: string }[] = [];
    server.use(
      http.post("/api/chat/threads", async ({ request }) => {
        bodies.push((await request.json()) as (typeof bodies)[number]);
        return bodies.length === 1 ? HttpResponse.error() : HttpResponse.json(THREAD, { status: 201 });
      }),
    );
    const router = open("/chat/nuevo");
    await userEvent.selectOptions(await screen.findByLabelText("Repositorio"), "otro");
    await userEvent.type(await field(), "hola");
    await userEvent.click(sendButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("No hay conexión con el servidor.");
    expect(await field()).toHaveValue("hola");
    await userEvent.click(sendButton());
    await waitFor(() => expect(router.state.location.pathname).toBe(`/chat/${THREAD.id}`));
    expect(bodies.map((body) => body.repo)).toEqual(["otro", "otro"]);
    expect(bodies[1].client_id).toBe(bodies[0].client_id);
  });

  it("does not repeat a thread that did start before the page was reloaded", async () => {
    serveChat();
    const bodies: { client_id: string; repo: string }[] = [];
    server.use(
      http.post("/api/chat/threads", async ({ request }) => {
        bodies.push((await request.json()) as (typeof bodies)[number]);
        return bodies.length === 1 ? HttpResponse.error() : HttpResponse.json(THREAD, { status: 201 });
      }),
    );
    const first = open("/chat/nuevo");
    await userEvent.selectOptions(await screen.findByLabelText("Repositorio"), "otro");
    await userEvent.type(await field(), "hola");
    await userEvent.click(sendButton());
    await screen.findByRole("alert");
    first.unmount();
    const router = open("/chat/nuevo");
    expect(await screen.findByLabelText("Repositorio")).toHaveValue("otro");
    await userEvent.click(sendButton());
    await waitFor(() => expect(router.state.location.pathname).toBe(`/chat/${THREAD.id}`));
    expect(bodies[1]).toEqual(bodies[0]);
    // Only the choices stay, for the next thread.
    expect(localStorage).toHaveLength(1);
    expect(JSON.stringify(localStorage)).not.toContain("hola");
  });

  const messages = `/api/chat/threads/${THREAD.id}/messages`;
  const busy = () => HttpResponse.json({ detail: "Otro chat está respondiendo." }, { status: 429 });

  async function failToSend(text: string) {
    server.use(http.post(messages, busy));
    await screen.findByText(/^Listo|se cerró/);
    await userEvent.type(await field(), text);
    await userEvent.click(sendButton());
    await screen.findByText(/El mensaje sigue aquí/);
  }

  it("still has an unsent message after leaving the thread or reloading", async () => {
    serveChat();
    const first = open(`/chat/${THREAD.id}`);
    await failToSend("no me pierdas");
    first.unmount();
    open(`/chat/${THREAD.id}`);
    expect(await screen.findByText("no me pierdas")).toBeInTheDocument();
    const sent = vi.fn();
    server.use(
      http.post(messages, async ({ request }) => {
        const body = (await request.json()) as { client_id: string; text: string };
        sent(body.text);
        return HttpResponse.json(item(4, { kind: "user", body: body.text, client_id: body.client_id }), { status: 202 });
      }),
    );
    await userEvent.click(await screen.findByRole("button", { name: "Reenviar" }));
    await waitFor(() => expect(sent).toHaveBeenCalledWith("no me pierdas"));
    await waitFor(() => expect(localStorage.length).toBe(0));
  });

  it("does not leave a hole when an old message is confirmed late", async () => {
    // The message did arrive, and so much came after it that it is not in the page loaded.
    serveChat();
    const page = { thread: THREAD, items: [item(80, { body: "lo último" })], more: true, rev: 90 };
    server.use(http.get(`/api/chat/threads/${THREAD.id}`, () => HttpResponse.json(page)));
    localStorage.setItem(`kband.chat.outgoing.${THREAD.id}`, JSON.stringify({ clientId: "viejo-01", text: "antiguo" }));
    server.use(
      http.post(messages, () => HttpResponse.json(item(5, { kind: "user", body: "antiguo", client_id: "viejo-01" }), { status: 202 })),
    );
    open(`/chat/${THREAD.id}`);
    await userEvent.click(await screen.findByRole("button", { name: "Reenviar" }));
    await waitFor(() => expect(screen.queryByText("antiguo")).toBeNull());
    expect(localStorage.length).toBe(0);
  });

  it("a late answer does not remove a newer unsent message", async () => {
    let answer: () => void = () => undefined;
    server.use(
      http.post(messages, async () => {
        await new Promise<void>((resolve) => (answer = resolve));
        return HttpResponse.json(item(4, { kind: "user", body: "uno", client_id: "uno-00001" }), { status: 202 });
      }),
    );
    const late = new ThreadStore(THREAD.id).send("uno", [], "uno-00001");
    await waitFor(() => expect(answer).not.toBeUndefined());
    await new Promise((resolve) => setTimeout(resolve, 50));
    localStorage.setItem(`kband.chat.outgoing.${THREAD.id}`, JSON.stringify({ clientId: "dos-00002", text: "dos" }));
    answer();
    await late;
    expect(localStorage.getItem(`kband.chat.outgoing.${THREAD.id}`)).toContain("dos");
  });

  it("adds a message taken back to what was being written", async () => {
    serveChat();
    open(`/chat/${THREAD.id}`);
    await failToSend("primero");
    await userEvent.type(await field(), "segundo");
    await userEvent.click(screen.getByRole("button", { name: "Editar" }));
    expect(await field()).toHaveValue("primero\n\nsegundo");
  });

  it("asks a failed question again, unless another message is waiting", async () => {
    const failed = item(3, { kind: "end", status: "failed", data: { reason: "agent_exited" } });
    serveChat([TURN[0], TURN[1], failed]);
    const asked: string[] = [];
    open(`/chat/${THREAD.id}`);
    await failToSend("pendiente");
    expect(screen.queryByRole("button", { name: "Reintentar" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Editar" }));
    server.use(
      http.post(messages, async ({ request }) => {
        asked.push(((await request.json()) as { text: string }).text);
        return busy();
      }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Reintentar" }));
    await waitFor(() => expect(asked).toEqual([TURN[0].body]));
    expect(await field()).toHaveValue("pendiente");
  });

  it("goes to login when the session expired, keeping the message", async () => {
    serveChat();
    const onUnauthorized = vi.fn();
    open(`/chat/${THREAD.id}`, onUnauthorized);
    await screen.findByText(/^Listo/);
    const expired = () => HttpResponse.json({ detail: "Authentication required." }, { status: 401 });
    server.use(http.post(messages, expired), http.get("/api/chat/threads", expired));
    await userEvent.type(await field(), "sigo aquí");
    await userEvent.click(sendButton());
    await waitFor(() => expect(onUnauthorized).toHaveBeenCalled());
    expect(localStorage.getItem(`kband.chat.outgoing.${THREAD.id}`)).toContain("sigo aquí");
  });

  it("loads the thread again when a piece is missing", async () => {
    serveChat([TURN[0]], { ...THREAD, status: "running" });
    open(`/chat/${THREAD.id}`);
    await screen.findByText("¿Dónde está la cola?", { selector: '[data-role="user"]' });
    serveChat(TURN);
    act(() => FakeEventSource.last.emit("delta", { id: "item-2", offset: 30, text: "…", rev: 9 }, "9"));
    expect(await screen.findByText("worker")).toBeInTheDocument();
  });

  it("notices a connection that is open but dead", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      serveChat();
      open(`/chat/${THREAD.id}`);
      await screen.findByText(/^Listo/);
      const source = FakeEventSource.last;
      act(() => source.emit("open"));
      await act(() => vi.advanceTimersByTimeAsync(30_000));
      act(() => source.emit("ping"));
      await act(() => vi.advanceTimersByTimeAsync(30_000));
      expect(FakeEventSource.last).toBe(source);
      await act(() => vi.advanceTimersByTimeAsync(20_000));
      expect(FakeEventSource.last).not.toBe(source);
    } finally {
      vi.useRealTimers();
    }
  });

  it("brings older messages when reaching the top", async () => {
    serveChat();
    server.use(
      http.get(`/api/chat/threads/${THREAD.id}`, ({ request }) => {
        const before = new URL(request.url).searchParams.get("before");
        return HttpResponse.json(
          before
            ? { thread: THREAD, items: [TURN[0]], more: false, rev: 4 }
            : { thread: THREAD, items: TURN.slice(1), more: true, rev: 4 },
        );
      }),
    );
    open(`/chat/${THREAD.id}`);
    await screen.findByText(/^Listo/);
    expect(screen.queryByText(TURN[0].body, { selector: '[data-role="user"]' })).toBeNull();
    const list = screen.getByRole("list", { name: "Conversación" });
    // jsdom has no layout: every height is 0, so give the scroller one.
    const scroller = list.parentElement?.parentElement as HTMLElement;
    Object.defineProperty(scroller, "clientHeight", { value: 500 });
    fireEvent.scroll(scroller);
    expect(await screen.findByText(TURN[0].body, { selector: '[data-role="user"]' })).toBeInTheDocument();
  });
});
