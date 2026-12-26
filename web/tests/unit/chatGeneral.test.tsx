import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { ChatView } from "@/features/chat/ChatView";
import type { ChatThread } from "@/features/chat/types";
import { AppShell } from "@/shell/AppShell";
import { server } from "./msw/server";

const ID = "a".repeat(32);
const thread: ChatThread = {
  id: ID, title: "Ideas", agent: "claude", repo: "", status: "idle", rev: 4, updated_at: 1, about: null,
};
const said = { id: "t", thread_id: ID, pos: 1, rev: 3, kind: "text", body: "Tres ideas.", data: {}, status: "done", created_at: 1 };
let sent: Record<string, unknown>[];

function open(path: string, meta: object, shown = thread) {
  server.use(
    http.get("/api/chat/status", () => HttpResponse.json({ enabled: true })),
    http.get("/api/chat/meta", () => HttpResponse.json({ agents: [{ name: "claude", label: "Claude", works: true }], repos: ["demo"], ...meta })),
    http.get("/api/chat/accounts", () => HttpResponse.json([])),
    http.get("/api/chat/agents/:name/choices", () => HttpResponse.json([])),
    http.get("/api/chat/threads", () => HttpResponse.json([shown])),
    http.get(`/api/chat/threads/${ID}`, () => HttpResponse.json({ thread: shown, items: [said], more: false, rev: 4 })),
    http.post("/api/chat/threads", async ({ request }) => {
      sent.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(shown, { status: 201 });
    }),
  );
  const router = createMemoryRouter(
    [{ element: <AppShell />, children: [{ path: "/chat", element: <ChatView /> }, { path: "/chat/:threadId", element: <ChatView /> }] }],
    { initialEntries: [path] },
  );
  render(
    <QueryClientProvider client={createAppQueryClient({ onUnauthorized: () => undefined })}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

describe("a thread about no repository", () => {
  beforeEach(() => {
    sent = [];
    localStorage.clear();
    vi.stubGlobal("EventSource", class { readyState = 1; addEventListener() {} removeEventListener() {} close() {} });
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("is chosen like a repository, and leaves out what needs one", async () => {
    open("/chat/nuevo", { general: true });
    const user = userEvent.setup();
    const repo = await screen.findByRole("combobox", { name: "Repositorio" });
    // A project first: the quick questions are about them.
    expect(repo).toHaveValue("demo");
    await user.selectOptions(await screen.findByRole("combobox", { name: "Permiso" }), "work");
    expect(screen.getByRole("list", { name: "Preguntas rápidas" })).toBeInTheDocument();

    await user.selectOptions(repo, "Ninguno · chat general");
    expect(screen.queryByRole("list", { name: "Preguntas rápidas" })).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Permiso" })).not.toBeInTheDocument();
    expect(screen.getByText(/no ve tus proyectos/)).toBeInTheDocument();
    await user.type(screen.getByRole("textbox", { name: "Mensaje" }), "Dame ideas");
    await user.click(screen.getByRole("button", { name: "Enviar" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    // The permission that was given for a project does not go with it.
    expect(sent[0]).toMatchObject({ repo: "", text: "Dame ideas", works: false });
  });

  it("is remembered for the next one", async () => {
    localStorage.setItem("kband.chat.attempt.new", JSON.stringify({ agent: "claude", repo: "" }));
    open("/chat/nuevo", { general: true });
    expect(await screen.findByRole("combobox", { name: "Repositorio" })).toHaveValue("");
  });

  it("is not offered by an older service", async () => {
    open("/chat/nuevo", {});
    expect(await screen.findByText("Repositorio: demo")).toBeInTheDocument();
  });

  it("can be the only thing there is", async () => {
    open("/chat/nuevo", { general: true, repos: [] });
    expect(await screen.findByText("¿En qué te ayudo?")).toBeInTheDocument();
    expect(screen.queryByText(/^Repositorio:/)).not.toBeInTheDocument();
  });

  it("says that it is general and offers no backlog item nor permission", async () => {
    open(`/chat/${ID}`, { general: true });
    expect(await screen.findByText("Tres ideas.")).toBeInTheDocument();
    expect(screen.getByText("General · claude")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Crear ficha" })).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Opciones del hilo" }));
    expect(await screen.findByRole("textbox", { name: "Nombre" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Permiso" })).not.toBeInTheDocument();
  });
});
