import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import { Accounts } from "@/features/chat/Accounts";
import { NewThread } from "@/features/chat/NewThread";
import { Prose } from "@/features/chat/Prose";
import type { ChatAccount } from "@/features/chat/types";
import { server } from "./msw/server";

const NEW = { url: "", code: "", detail: "", asks: false };

function open(first: ChatAccount[] | number) {
  let accounts = first;
  const orders: string[] = [];
  server.use(
    http.get("/api/chat/accounts", () =>
      typeof accounts === "number" ? HttpResponse.json({ detail: "No existe." }, { status: accounts }) : HttpResponse.json(accounts)),
    http.post("/api/chat/accounts/:name/:order", ({ params }) => {
      orders.push(`${String(params.name)} ${String(params.order)}`);
      return HttpResponse.json(accounts);
    }),
  );
  render(
    <QueryClientProvider client={createAppQueryClient({ onUnauthorized: () => undefined })}>
      <Accounts />
    </QueryClientProvider>,
  );
  return { orders, set: (next: ChatAccount[]) => { accounts = next; } };
}

const codex = (attempt: ChatAccount["attempt"] = null, connected = false): ChatAccount[] => [
  { name: "codex", label: "Codex", connected, attempt },
];

describe("the agents of the person", () => {
  it("shows the code to type and notices by itself that it is done", async () => {
    const { orders, set } = open(codex());
    await userEvent.click(await screen.findByRole("button", { name: /Tus agentes/ }));
    await userEvent.click(screen.getByRole("button", { name: /Codex.*Sin conectar/ }));
    set(codex({ ...NEW, state: "starting" }));
    await userEvent.click(screen.getByRole("button", { name: "Conectar Codex" }));
    expect(await screen.findByText(/Preparando el enlace/)).toBeInTheDocument();
    set(codex({ ...NEW, state: "waiting", url: "https://auth.openai.com/codex/device", code: "AB12-CD34E" }));
    expect(await screen.findByText("AB12-CD34E", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Abrir la página de Codex" })).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.queryByRole("textbox")).toBeNull();
    set(codex({ ...NEW, state: "done" }, true));
    expect(await screen.findByText(/Codex está conectado/, {}, { timeout: 4000 })).toBeInTheDocument();
    expect(orders).toEqual(["codex login"]);
  });

  it("can be given up", async () => {
    const { orders, set } = open(codex({ ...NEW, state: "waiting", url: "https://auth.openai.com/x", code: "AB12-CD34E" }));
    await userEvent.click(await screen.findByRole("button", { name: /Tus agentes/ }));
    await userEvent.click(screen.getByRole("button", { name: /Codex.*Sin conectar/ }));
    set(codex());
    await userEvent.click(screen.getByRole("button", { name: "Cancelar" }));
    expect(await screen.findByRole("button", { name: "Conectar Codex" })).toBeInTheDocument();
    expect(orders).toEqual(["codex stop"]);
  });

  it("tells that another account was not connected, and the one of before goes on", async () => {
    open(codex({ ...NEW, state: "failed", detail: "Ha pasado demasiado tiempo." }, true));
    await userEvent.click(await screen.findByRole("button", { name: /Tus agentes/ }));
    await userEvent.click(screen.getByRole("button", { name: /Codex.*Conectado/ }));
    expect(screen.getByRole("alert")).toHaveTextContent("Ha pasado demasiado tiempo.");
    expect(screen.getByRole("status")).toHaveTextContent("Codex está conectado");
  });

  it("is the way out when no agent is ready", async () => {
    server.use(
      http.get("/api/chat/meta", () => HttpResponse.json({ agents: [], repos: ["demo"] })),
      http.get("/api/chat/accounts", () => HttpResponse.json(codex())),
    );
    render(
      <QueryClientProvider client={createAppQueryClient({ onUnauthorized: () => undefined })}>
        <MemoryRouter>
          <NewThread />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByRole("button", { name: /Tus agentes.*Conecta Codex/ })).toBeInTheDocument();
    expect(await screen.findByText("Conecta uno de los tuyos para empezar.")).toBeInTheDocument();
  });

  it("is not there without agents to connect, nor with an older service", async () => {
    for (const first of [[], 404]) {
      open(first);
      await waitFor(() => expect(screen.queryByRole("button", { name: /Tus agentes/ })).toBeNull());
    }
  });

  it("does not turn a file of the server into a link", () => {
    render(<Prose text="Está en [dato.txt](file:///repo/dato.txt)" />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.getByText("dato.txt")).toBeInTheDocument();
  });
});
