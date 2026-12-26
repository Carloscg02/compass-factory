import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { ChatView } from "@/features/chat/ChatView";
import { TaskConversations } from "@/features/chat/Conversations";
import type { ChatItem, ChatThread } from "@/features/chat/types";
import { AppShell } from "@/shell/AppShell";
import { server } from "./msw/server";

const TASK = { task_id: "task-1", title: "Avisos", status: "FAILED", repo_path: "/srv/web-demo" };
const THREAD: ChatThread = {
  id: "a".repeat(32), title: "¿Por qué falló?", agent: "opencode", repo: "demo", status: "idle", rev: 4,
  updated_at: Date.now() / 1000, about: { task_id: "task-1", title: "Avisos" },
};
const item = (pos: number, fields: Partial<ChatItem>): ChatItem => ({
  id: `item-${pos}`, pos, rev: pos, kind: "text", body: "", status: "done", client_id: null, thread_id: "a".repeat(32), data: {}, ...fields,
});

let sent: Record<string, unknown>[];

function serve({ threads = [] as ChatThread[], thread = THREAD, items = [] as ChatItem[], repos = ["demo", "otro"] } = {}) {
  const made = async ({ request }: { request: Request }) => {
    sent.push((await request.json()) as Record<string, unknown>);
    return HttpResponse.json(thread, { status: 201 });
  };
  server.use(
    http.get("/api/chat/status", () => HttpResponse.json({ enabled: true })),
    http.get("/api/chat/meta", () => HttpResponse.json({ agents: [{ name: "opencode", label: "opencode" }], repos })),
    http.get("/api/chat/threads", () => HttpResponse.json([thread])),
    http.get("/api/chat/tasks/task-1/threads", () => HttpResponse.json(threads)),
    http.post("/api/chat/threads", made),
    http.post("/api/chat/tasks/task-1/threads", made),
    http.get(`/api/chat/threads/${THREAD.id}`, () => HttpResponse.json({ thread, items, more: false, rev: 9 })),
    http.get("/api/meta", () => HttpResponse.json({ repos: [{ alias: "demo", path: "/srv/web-demo" }], workflows: [] })),
    http.get("/api/tasks", () => HttpResponse.json({ tasks: [] })),
    http.get("/api/tasks/task-1", () => HttpResponse.json({ task: TASK, step_runs: [] })),
    http.get("/api/tasks/task-2", () => HttpResponse.json({ detail: "not found" }, { status: 404 })),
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
          { path: "/tasks/:taskId", element: <TaskConversations taskId="task-1" /> },
          { path: "/backlog/:itemId", element: <h1>Ficha</h1> },
          { path: "/chat", element: <ChatView /> },
          { path: "/chat/:threadId", element: <ChatView /> },
        ],
      },
    ],
    { initialEntries: [path] },
  );
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

const field = () => screen.findByRole("textbox", { name: "Mensaje" });

describe("the chat knows the projects", () => {
  const originals = { EventSource: globalThis.EventSource, ResizeObserver: globalThis.ResizeObserver };
  beforeEach(() => {
    localStorage.clear();
    sent = [];
    globalThis.EventSource = class {
      addEventListener() {}
      removeEventListener() {}
      close() {}
    } as unknown as typeof EventSource;
    globalThis.ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  });
  afterEach(() => Object.assign(globalThis, originals));

  it("asks a usual question with one tap, without touching what was being written", async () => {
    serve();
    const router = open("/chat/nuevo");
    await userEvent.selectOptions(await screen.findByLabelText("Repositorio"), "otro");
    await userEvent.type(await field(), "a medias");
    await userEvent.click(screen.getByRole("button", { name: "¿Qué hago ahora?" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/chat/${THREAD.id}`));
    expect(sent).toEqual([
      {
        agent: "opencode", repo: "otro", text: "¿Qué hago ahora?", images: [], options: {}, works: false, client_id: expect.any(String),
        time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      },
    ]);
    await screen.findByRole("heading", { level: 1, name: THREAD.title });
    await router.navigate("/chat/nuevo");
    // The next thread starts with the same choices.
    expect(await screen.findByLabelText("Repositorio")).toHaveValue("otro");
    expect(await field()).toHaveValue("a medias");
  });

  it("keeps a usual question that could not be sent", async () => {
    serve();
    server.use(http.post("/api/chat/threads", () => HttpResponse.error()));
    open("/chat/nuevo");
    await userEvent.click(await screen.findByRole("button", { name: "¿Cómo va todo?" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No hay conexión con el servidor.");
    expect(await field()).toHaveValue("¿Cómo va todo?");
  });

  it("goes from a task without threads to a new one that knows it", async () => {
    serve();
    const router = open("/tasks/task-1");
    await userEvent.click(await screen.findByRole("link", { name: "Preguntar en el chat" }));
    expect(await field()).toHaveValue("¿Por qué se detuvo esta tarea y qué me recomiendas hacer?");
    expect(screen.getByRole("link", { name: /^Avisos/ })).toHaveAttribute("href", "/tasks/task-1");
    expect(screen.getByText("Repositorio: demo")).toBeVisible();
    expect(screen.queryByRole("list", { name: "Preguntas rápidas" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Enviar" }));
    await waitFor(() => expect(router.state.location.pathname).toBe(`/chat/${THREAD.id}`));
    expect(sent[0]).not.toHaveProperty("repo");
    // It is not an item: it can only give birth to a new one.
    expect(await screen.findByRole("link", { name: /^Avisos/ })).toHaveAttribute("href", "/tasks/task-1");
    expect(screen.queryByRole("button", { name: "Actualizar ficha" })).toBeNull();
  });

  it("offers the threads a task already has", async () => {
    serve({ threads: [THREAD] });
    open("/tasks/task-1");
    const list = await screen.findByRole("list", { name: "Conversaciones" });
    expect(within(list).getByRole("link")).toHaveAttribute("href", `/chat/${THREAD.id}`);
    expect(screen.getByRole("link", { name: "Empezar otra" })).toHaveAttribute("href", "/chat/nuevo?tarea=task-1");
  });

  it("offers nothing where there is no chat", async () => {
    serve();
    let asked = 0;
    server.use(
      http.get("/api/chat/status", () => {
        asked += 1;
        return HttpResponse.json({ enabled: false });
      }),
    );
    open("/tasks/task-1");
    await waitFor(() => expect(asked).toBeGreaterThan(0));
    expect(screen.queryByRole("link", { name: "Preguntar en el chat" })).toBeNull();
  });

  it("offers nothing when the chat service is older and knows nothing of tasks", async () => {
    serve();
    let asked = 0;
    server.use(
      http.get("/api/chat/tasks/task-1/threads", () => {
        asked += 1;
        return HttpResponse.json({ detail: "Not Found" }, { status: 404 });
      }),
    );
    open("/tasks/task-1");
    await waitFor(() => expect(asked).toBeGreaterThan(0));
    await waitFor(() => expect(screen.queryByRole("link", { name: "Preguntar en el chat" })).toBeNull());
  });

  it("sends the hours of this browser with every message, and says what could not be read", async () => {
    const unread = item(1, { kind: "note", data: { reason: "state", at: "10:32 del jueves", unread: true } });
    serve({ items: [unread] });
    server.use(
      http.post(`/api/chat/threads/${THREAD.id}/messages`, async ({ request }) => {
        sent.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json(item(2, { kind: "user", client_id: sent[0].client_id as string }));
      }),
    );
    open(`/chat/${THREAD.id}`);
    expect(await screen.findByText(/^No se pudo leer el estado/)).toBeVisible();
    await userEvent.type(await field(), "hola");
    await userEvent.click(screen.getByRole("button", { name: "Enviar" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].time_zone).toBe(Intl.DateTimeFormat().resolvedOptions().timeZone);
  });

  it("explains a task that is gone or whose repository the chat cannot read", async () => {
    serve({ repos: ["otro"] });
    const router = open("/chat/nuevo?tarea=task-2");
    expect(await screen.findByText("No se pudo cargar la tarea")).toBeVisible();
    await router.navigate("/chat/nuevo?tarea=task-1");
    expect(await screen.findByText("El chat no tiene acceso al repositorio demo")).toBeVisible();
  });

  it("opens its own pages inside and the others outside", async () => {
    const body = "Mira [Avisos](/tasks/task-1), [Cola](/backlog/bl-1), [fuera](https://example.com) y [raro](/api/x).";
    const at = "10:32 del jueves 24-12-2026";
    serve({
      thread: { ...THREAD, about: null },
      items: [item(1, { kind: "user", body: "hola" }), item(2, { kind: "note", data: { reason: "state", at } }), item(3, { body })],
    });
    const router = open(`/chat/${THREAD.id}`);
    expect(await screen.findByText(`Ha leído el estado de tus proyectos a las 10:32.`)).toBeVisible();
    for (const name of ["fuera", "raro"]) {
      expect(screen.getByRole("link", { name })).toHaveAttribute("target", "_blank");
    }
    expect(screen.getByRole("link", { name: "Avisos" })).not.toHaveAttribute("target");
    await userEvent.click(screen.getByRole("link", { name: "Cola" }));
    expect(router.state.location.pathname).toBe("/backlog/bl-1");
  });
});
