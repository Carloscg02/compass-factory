import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import type { Bot, BotGrant, BotProposal } from "@/api/types";
import { BotProposals } from "@/features/backlog/BotProposals";
import { BotsPanel } from "@/features/factory/BotsPanel";
import metaFixture from "../fixtures/api/meta.json";
import { server } from "./msw/server";

const BOT: Bot = {
  bot_id: "0123456789ab",
  name: "Muse",
  created_at: "2026-12-27T10:00:00Z",
  last_used_at: null,
  grants: [{ repo_alias: "alpha", level: "propose", daily_proposals: 5, daily_launches: 2 }],
  recent_calls: [{ at: "2026-12-27T10:00:00Z", tool: "launch_item", repo_alias: "alpha", outcome: "refused" }],
};
const PROPOSAL: BotProposal = {
  proposal_id: "abcdef012345",
  bot_name: "Muse",
  repo_alias: "alpha",
  title: "Modo oscuro",
  reason: "Lo piden\n<!-- oculto -->",
  details: "",
  created_at: "2026-12-27T10:00:00Z",
};

function show(view: ReactElement) {
  const client = createAppQueryClient({ onUnauthorized: vi.fn() });
  client.setDefaultOptions({ queries: { retry: false }, mutations: { retry: false } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{view}</MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => server.use(http.get("/api/meta", () => HttpResponse.json(metaFixture))));

describe("BotsPanel", () => {
  it("creates a bot and shows its key once", async () => {
    const sent = vi.fn();
    server.use(
      http.post("/api/bots", async ({ request }) => {
        sent(await request.json());
        return HttpResponse.json({ bot: BOT, key: "kband_secreta", mcp_path: "/mcp" }, { status: 201 });
      }),
    );
    const user = userEvent.setup();
    show(<BotsPanel />);
    await user.click(await screen.findByRole("button", { name: "Conectar un bot" }));
    const create = screen.getByRole("button", { name: "Crear clave", hidden: true });
    await user.type(screen.getByLabelText("Nombre"), "Muse");
    expect(create).toBeDisabled(); // No project yet.
    await user.selectOptions(await screen.findByLabelText("alpha"), "launch");
    await user.selectOptions(screen.getByLabelText("Lanzamientos al día en alpha"), "1");
    await user.click(create);
    expect(await screen.findByText("kband_secreta")).toBeInTheDocument();
    expect(screen.getByText(`${window.location.origin}/mcp`)).toBeInTheDocument();
    // The message for the bot goes to its chat: it must not carry the key.
    expect(screen.getByText(/Crea un conector MCP/).textContent).not.toContain("kband_secreta");
    expect(sent).toHaveBeenCalledWith({
      name: "Muse",
      grants: [{ repo_alias: "alpha", level: "launch", daily_proposals: 5, daily_launches: 1 }],
    });
    await user.click(screen.getByRole("button", { name: "Ya la he guardado" }));
    expect(screen.queryByText("kband_secreta")).not.toBeInTheDocument();
  });

  it("offers Dirigir, hides daily limits and updates the footer notice", async () => {
    const sent = vi.fn();
    server.use(
      http.get("/api/bots", () => HttpResponse.json({ bots: [], mcp_path: "/mcp" })),
      http.post("/api/bots", async ({ request }) => {
        const body = (await request.json()) as { name: string; grants: BotGrant[] };
        sent(body);
        return HttpResponse.json(
          { bot: { ...BOT, name: body.name, grants: body.grants }, key: "kband_direct", mcp_path: "/mcp" },
          { status: 201 },
        );
      }),
    );
    const user = userEvent.setup();
    show(<BotsPanel />);
    await user.click(await screen.findByRole("button", { name: "Conectar un bot" }));
    await user.type(screen.getByLabelText("Nombre"), "Direct");
    await user.selectOptions(await screen.findByLabelText("alpha"), "direct");
    expect(
      screen.getByText(
        "Control operativo total en este proyecto: backlog, tareas, diffs, decisiones y aprobaciones (con confirmación extra al fusionar).",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Propuestas al día en alpha")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Lanzamientos al día en alpha")).not.toBeInTheDocument();
    expect(
      screen.getByText(
        "Lo que un bot consulta sale hacia su proveedor: títulos, resúmenes y estados. Con «Dirigir», el proveedor del agente puede recibir código y el contenido de los diffs de los proyectos con «Dirigir»; además, el bot puede operar la fábrica, aprobar y fusionar. Fusionar o aprobar tareas de alto riesgo requiere confirmación extra fuera de banda.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Ningún bot puede aprobar ni fusionar/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Crear clave", hidden: true }));
    await waitFor(() =>
      expect(sent).toHaveBeenCalledWith({
        name: "Direct",
        grants: [
          { repo_alias: "alpha", level: "direct", daily_proposals: 5, daily_launches: 2 },
        ],
      }),
    );
  });

  it("shows the privacy notice for grants with and without Dirigir", async () => {
    server.use(http.get("/api/bots", () => HttpResponse.json({ bots: [], mcp_path: "/mcp" })));
    const user = userEvent.setup();
    show(<BotsPanel />);
    await user.click(await screen.findByRole("button", { name: "Conectar un bot" }));
    const withoutDirect =
      "Lo que un bot consulta sale hacia su proveedor: títulos, resúmenes y estados, nunca código. Ningún bot puede aprobar ni fusionar.";
    const withDirect =
      "Lo que un bot consulta sale hacia su proveedor: títulos, resúmenes y estados. Con «Dirigir», el proveedor del agente puede recibir código y el contenido de los diffs de los proyectos con «Dirigir»; además, el bot puede operar la fábrica, aprobar y fusionar. Fusionar o aprobar tareas de alto riesgo requiere confirmación extra fuera de banda.";
    expect(screen.getByText(withoutDirect)).toBeInTheDocument();
    expect(screen.queryByText(withDirect)).not.toBeInTheDocument();

    await user.selectOptions(await screen.findByLabelText("alpha"), "direct");
    expect(screen.getByText(withDirect)).toBeInTheDocument();
    expect(screen.queryByText(withoutDirect)).not.toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("alpha"), "read");
    expect(screen.getByText(withoutDirect)).toBeInTheDocument();
    expect(screen.queryByText(withDirect)).not.toBeInTheDocument();
  });

  it("shows what a bot did and asks before removing it", async () => {
    const removed = vi.fn();
    server.use(
      http.get("/api/bots", () => HttpResponse.json({ bots: [BOT], mcp_path: "/mcp" })),
      http.delete("/api/bots/:id", ({ params }) => {
        removed(params.id);
        return HttpResponse.json({ revoked: true });
      }),
    );
    const user = userEvent.setup();
    show(<BotsPanel />);
    await user.click(await screen.findByRole("button", { name: /Muse/ }));
    expect(screen.getByText(/launch_item · alpha · rechazado/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Retirar acceso" }));
    expect(removed).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Sí, retirar" }));
    await waitFor(() => expect(removed).toHaveBeenCalledWith(BOT.bot_id));
  });

  it("keeps what was written when it cannot be saved", async () => {
    server.use(
      http.get("/api/bots", () => HttpResponse.json({ bots: [BOT], mcp_path: "/mcp" })),
      http.patch("/api/bots/:id", () => HttpResponse.json({ detail: "Ya hay un bot" }, { status: 400 })),
    );
    const user = userEvent.setup();
    show(<BotsPanel />);
    await user.click(await screen.findByRole("button", { name: /Muse/ }));
    await screen.findByLabelText("alpha");
    await user.type(screen.getByLabelText("Nombre"), " 2");
    await user.click(screen.getByRole("button", { name: "Guardar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Ya hay un bot");
    expect(screen.getByLabelText("Nombre")).toHaveValue("Muse 2");
  });

  it("does not save without knowing the projects", async () => {
    server.use(
      http.get("/api/bots", () => HttpResponse.json({ bots: [BOT], mcp_path: "/mcp" })),
      http.get("/api/meta", () => HttpResponse.json({ detail: "Roto" }, { status: 500 })),
    );
    const user = userEvent.setup();
    show(<BotsPanel />);
    await user.click(await screen.findByRole("button", { name: /Muse/ }));
    expect(await screen.findByText(/No se pudieron cargar tus proyectos/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Guardar" })).toBeDisabled();
  });

  it("offers to retry when the bots cannot be read", async () => {
    server.use(http.get("/api/bots", () => HttpResponse.json({ detail: "Roto" }, { status: 500 })));
    show(<BotsPanel />);
    expect(await screen.findByText("No se pudieron cargar tus bots")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reintentar" })).toBeInTheDocument();
  });
});

describe("BotProposals", () => {
  it("shows everything the bot wrote and settles it", async () => {
    let waiting = [PROPOSAL];
    const settled = vi.fn();
    server.use(
      http.get("/api/bot-proposals", () => HttpResponse.json({ proposals: waiting })),
      http.post("/api/bot-proposals/:id/:how", ({ params }) => {
        settled(params.id, params.how);
        waiting = [];
        return HttpResponse.json({});
      }),
    );
    const user = userEvent.setup();
    show(<BotProposals />);
    await user.click(await screen.findByRole("button", { name: /Modo oscuro/ }));
    const sheet = within(screen.getByRole("dialog"));
    expect(sheet.getByText(/<!-- oculto -->/)).toBeInTheDocument();
    await user.click(sheet.getByRole("button", { name: "Añadir al backlog" }));
    await waitFor(() => expect(settled).toHaveBeenCalledWith(PROPOSAL.proposal_id, "accept"));
    await waitFor(() => expect(screen.queryByText("Modo oscuro")).not.toBeInTheDocument());
  });

  it("does not take any space without proposals, nor shows those of another project", async () => {
    server.use(http.get("/api/bot-proposals", () => HttpResponse.json({ proposals: [PROPOSAL] })));
    show(
      <>
        <BotProposals repo="beta" />
        <BotProposals repo="alpha" />
      </>,
    );
    expect(await screen.findAllByRole("button", { name: /Modo oscuro/ })).toHaveLength(1);
  });
});
