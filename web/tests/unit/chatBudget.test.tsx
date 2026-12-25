import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { ChatView } from "@/features/chat/ChatView";
import type { ChatBudget, ChatThread } from "@/features/chat/types";
import { AppShell } from "@/shell/AppShell";
import { server } from "./msw/server";

const ID = "a".repeat(32);
const thread = (agent: string): ChatThread => ({
  id: ID, title: "Hilo", agent, repo: "demo", status: "idle", rev: 4, updated_at: 1, about: null,
});
const ANSWER = { id: "i", pos: 1, rev: 1, kind: "text", body: "Hola", status: "done", client_id: null, thread_id: ID, data: {} };

const FAILED = { ...ANSWER, id: "f", pos: 3, kind: "end", body: "", status: "failed", data: { reason: "silent" } };

let asked: number;

function open(path: string, budget: ChatBudget, agent = "codex") {
  server.use(
    http.get("/api/chat/status", () => HttpResponse.json({ enabled: true })),
    http.get("/api/chat/meta", () =>
      HttpResponse.json({
        agents: [{ name: "opencode", label: "opencode", billed: false }, { name: "codex", label: "Codex", billed: true }],
        repos: ["demo"],
      })),
    http.get("/api/chat/budget", () => {
      asked += 1;
      return HttpResponse.json(budget);
    }),
    http.get("/api/chat/threads", () => HttpResponse.json([thread(agent)])),
    http.get(`/api/chat/threads/${ID}`, () => HttpResponse.json({ thread: thread(agent), items: [ANSWER, FAILED], more: false, rev: 4 })),
  );
  const client = createAppQueryClient({ onUnauthorized: () => undefined });
  const router = createMemoryRouter(
    [{ element: <AppShell />, children: [{ path: "/chat", element: <ChatView /> }, { path: "/chat/:threadId", element: <ChatView /> }] }],
    { initialEntries: [path] },
  );
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

const write = async () => userEvent.type(await screen.findByRole("textbox", { name: "Mensaje" }), "hola");
const sendButton = () => screen.getByRole("button", { name: "Enviar" });

describe("agents that cost money", () => {
  beforeEach(() => {
    asked = 0;
    localStorage.clear();
    vi.stubGlobal("EventSource", class { readyState = 1; addEventListener() {} removeEventListener() {} close() {} });
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("says what is left only when one is chosen", async () => {
    open("/chat/nuevo", { remaining: 3, reason: null });
    await write();
    expect(asked).toBe(0);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Agente" }), "Codex · tu cuenta");
    expect(await screen.findByText("Usa tu cuenta: quedan 3 mensajes este mes.")).toBeInTheDocument();
    expect(sendButton()).toBeEnabled();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Agente" }), "opencode");
    expect(screen.queryByText(/Usa tu cuenta/)).toBeNull();
  });

  it("does not send, nor offer questions, when nothing is left", async () => {
    open("/chat/nuevo", { remaining: 0, reason: "El chat ya ha usado sus llamadas." });
    await write();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Agente" }), "Codex · tu cuenta");
    expect(await screen.findByText("El chat ya ha usado sus llamadas.")).toBeInTheDocument();
    expect(sendButton()).toBeDisabled();
    expect(screen.getByRole("button", { name: "¿Cómo va todo?" })).toBeDisabled();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Agente" }), "opencode");
    expect(sendButton()).toBeEnabled();
  });

  it("in a thread, stops messages and items alike", async () => {
    open(`/chat/${ID}`, { remaining: 0, reason: "Sin saldo." });
    expect(await screen.findByText("Sin saldo.")).toBeInTheDocument();
    await write();
    expect(sendButton()).toBeDisabled();
    expect(screen.getByRole("button", { name: "Crear ficha" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Reintentar" })).toBeNull();
  });

  it("does not ask for a free one", async () => {
    open(`/chat/${ID}`, { remaining: 1, reason: null }, "opencode");
    await write();
    await waitFor(() => expect(sendButton()).toBeEnabled());
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeEnabled();
    expect(asked).toBe(0);
  });
});
