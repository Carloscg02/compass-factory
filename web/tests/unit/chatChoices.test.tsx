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
const base: ChatThread = {
  id: ID, title: "Hilo", agent: "claude", repo: "demo", status: "idle", rev: 4, updated_at: 1, about: null,
};
const option = (value: string) => ({ value, name: value.toUpperCase() });
const OFFERED = [
  { id: "model", kind: "model", value: "uno", options: [option("uno"), option("dos")] },
  { id: "effort", kind: "effort", value: "bajo", options: [option("bajo"), option("alto")] },
];

let sent: unknown[];

function open(path: string, choices: () => Response | Promise<Response>, thread = base) {
  server.use(
    http.get("/api/chat/status", () => HttpResponse.json({ enabled: true })),
    http.get("/api/chat/meta", () =>
      HttpResponse.json({ agents: [{ name: "claude", label: "Claude" }, { name: "codex", label: "Codex" }], repos: ["demo"] })),
    http.get("/api/chat/accounts", () => HttpResponse.json([])),
    http.get("/api/chat/agents/:name/choices", choices),
    http.get("/api/chat/threads", () => HttpResponse.json([thread])),
    http.get(`/api/chat/threads/${ID}`, () => HttpResponse.json({ thread, items: [], more: false, rev: 4 })),
    http.post("/api/chat/threads", async ({ request }) => {
      sent.push(await request.json());
      return HttpResponse.json(thread, { status: 201 });
    }),
    http.patch(`/api/chat/threads/${ID}`, async ({ request }) => {
      const body = (await request.json()) as Partial<ChatThread>;
      sent.push(body);
      return HttpResponse.json({ ...thread, ...body, rev: 5 });
    }),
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

const all = () => HttpResponse.json(OFFERED);
const select = (name: string) => screen.findByRole("combobox", { name });
const message = async () => userEvent.type(await screen.findByRole("textbox", { name: "Mensaje" }), "hola");
const sendButton = () => screen.getByRole("button", { name: "Enviar" });

describe("choosing the model", () => {
  beforeEach(() => {
    sent = [];
    localStorage.clear();
    vi.stubGlobal("EventSource", class { readyState = 1; addEventListener() {} removeEventListener() {} close() {} });
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("sends only what was chosen, and forgets it with another agent", async () => {
    open("/chat/nuevo", all);
    expect(await select("Modelo")).toHaveDisplayValue("Predeterminado (UNO)");
    await userEvent.selectOptions(await select("Modelo"), "dos");
    await userEvent.selectOptions(await select("Agente"), "Codex");
    expect(await select("Modelo")).toHaveValue("");
    // And it can be left to the agent again.
    await userEvent.selectOptions(await select("Modelo"), "dos");
    await userEvent.selectOptions(await select("Modelo"), "");
    await userEvent.selectOptions(await select("Razonamiento"), "alto");
    await message();
    await userEvent.click(sendButton());
    await waitFor(() => expect(sent).toMatchObject([{ agent: "codex", options: { effort: "alto" } }]));
    expect((sent[0] as { options: object }).options).toEqual({ effort: "alto" });
  });

  it("waits to know whether the last choice is still offered", async () => {
    localStorage.setItem("kband.chat.attempt.new", JSON.stringify({ agent: "claude", repo: "demo", options: { model: "retirado", effort: "alto" } }));
    let tell = () => {};
    const told = new Promise<void>((resolve) => (tell = resolve));
    open("/chat/nuevo", async () => {
      await told;
      return all();
    });
    await message();
    expect(sendButton()).toBeDisabled();
    tell();
    expect(await select("Modelo")).toHaveValue("");
    await userEvent.click(sendButton());
    await waitFor(() => expect(sent).toHaveLength(1));
    expect((sent[0] as { options: object }).options).toEqual({ effort: "alto" });
  });

  it("shows the efforts of the model that is chosen, and forgets one it does not have", async () => {
    open("/chat/nuevo", all);
    await userEvent.selectOptions(await select("Razonamiento"), "alto");
    server.use(
      http.get("/api/chat/agents/:name/choices", ({ request }) =>
        HttpResponse.json(new URL(request.url).searchParams.get("model") === "dos" ? OFFERED.slice(0, 1) : OFFERED)),
    );
    await userEvent.selectOptions(await select("Modelo"), "dos");
    await message();
    await waitFor(() => expect(sendButton()).toBeEnabled());
    expect(screen.queryByRole("combobox", { name: "Razonamiento" })).toBeNull();
    await userEvent.click(sendButton());
    await waitFor(() => expect(sent).toHaveLength(1));
    expect((sent[0] as { options: object }).options).toEqual({ model: "dos" });
  });

  it("says apart that the model was refused, with the name as it was", async () => {
    open(`/chat/${ID}`, all);
    server.use(http.patch(`/api/chat/threads/${ID}`, () => HttpResponse.json({ detail: "Ya no se ofrece." }, { status: 422 })));
    await userEvent.click(await screen.findByRole("button", { name: "Opciones del hilo" }));
    await userEvent.selectOptions(await select("Modelo"), "dos");
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(await screen.findByText("Ya no se ofrece.")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Nombre" })).toBeValid();
  });

  it("lets another be chosen when the agent refuses one of its own list", async () => {
    const thread = { ...base, options: { model: "dos" } };
    open(`/chat/${ID}`, all, thread);
    server.use(
      http.get("/api/chat/agents/:name/choices", ({ request }) =>
        new URL(request.url).searchParams.get("model") === "dos"
          ? HttpResponse.json({ detail: "x" }, { status: 409 })
          : HttpResponse.json([{ ...OFFERED[0], options: [option("uno"), option("dos"), option("tres")] }])),
    );
    await userEvent.click(await screen.findByRole("button", { name: "Opciones del hilo" }));
    expect(await screen.findByText(/no acepta ahora ese modelo/)).toBeInTheDocument();
    await userEvent.selectOptions(await select("Modelo"), "tres");
    await waitFor(() => expect(screen.queryByText(/no acepta ahora/)).toBeNull());
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    await waitFor(() => expect(sent).toEqual([{ options: { model: "tres" } }]));
  });

  it("works with a service that does not offer any, and says when it fails", async () => {
    open("/chat/nuevo", () => HttpResponse.json({ detail: "No existe." }, { status: 404 }));
    await message();
    await waitFor(() => expect(sendButton()).toBeEnabled());
    expect(screen.queryByRole("combobox", { name: "Modelo" })).toBeNull();
    expect(screen.queryByText(/no se puede elegir/)).toBeNull();
    server.use(http.get("/api/chat/agents/:name/choices", () => HttpResponse.json({ detail: "x" }, { status: 409 })));
    await userEvent.selectOptions(await select("Agente"), "Codex");
    expect(await screen.findByText(/Ahora no se puede elegir modelo/)).toBeInTheDocument();
    expect(sendButton()).toBeEnabled();
  });

  it("changes it in an open thread, which shows one that is gone", async () => {
    open(`/chat/${ID}`, all, { ...base, options: { model: "retirado" } });
    expect(await screen.findByText("demo · claude · retirado")).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Opciones del hilo" }));
    expect(await select("Modelo")).toHaveDisplayValue("retirado · no disponible");
    await userEvent.selectOptions(await select("Modelo"), "dos");
    await userEvent.click(screen.getByRole("button", { name: "Guardar" }));
    expect(await screen.findByText("demo · claude · dos")).toBeInTheDocument();
    expect(sent).toEqual([{ options: { model: "dos" } }]);
  });
});
