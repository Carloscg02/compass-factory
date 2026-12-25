import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import type {
  ApplyDiscoverySplitBody,
  BacklogItem,
  DiscoverySessionRecord,
  MetaResponse,
} from "@/api/types";
import { SessionChat } from "@/features/discovery/SessionChat";
import metaFixture from "../fixtures/api/meta.json";
import sessionFixture from "../fixtures/api/discovery-session.json";
import { server } from "./msw/server";

const META = metaFixture as unknown as MetaResponse;
const BASE_SESSION = sessionFixture.session as unknown as DiscoverySessionRecord;

function renderSessionChat(sessionId = "disc-b38c6153") {
  const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
  queryClient.setDefaultOptions({
    queries: { retry: false },
    mutations: { retry: false },
  });

  const router = createMemoryRouter(
    [
      {
        path: "/discovery/:sessionId",
        element: <SessionChat sessionId={sessionId} meta={META} />,
      },
      {
        path: "/backlog/:itemId",
        element: <h1>Backlog Detail Route</h1>,
      },
    ],
    { initialEntries: [`/discovery/${sessionId}`] },
  );

  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );

  return { router };
}

describe("SessionChat Backlog Integration", () => {
  it("saves an active Discovery session to Backlog and shows confirmation link", async () => {
    let saveCalled = false;
    const savedItem: BacklogItem = {
      item_id: "bl-saved-101",
      repo_alias: BASE_SESSION.repo_alias,
      repo_path: BASE_SESSION.repo_path,
      parent_id: null,
      kind: "feature",
      title: "Implement auth audit endpoint",
      summary: "Add read-only endpoint and tests for audit trail.",
      details_md: BASE_SESSION.latest_brief ?? "",
      priority: "P2",
      status: "OPEN",
      position: 0,
      discovery_session_id: BASE_SESSION.session_id,
      task_id: null,
      source_key: null,
      created_at: "2026-12-12T10:00:00Z",
      updated_at: "2026-12-12T10:00:00Z",
      task_status: null,
      discovery_status: "ACTIVE",
    };

    server.use(
      http.get("/api/discovery/sessions/disc-b38c6153", () =>
        HttpResponse.json({ session: BASE_SESSION }),
      ),
      http.get("/api/backlog", () => HttpResponse.json({ items: [] })),
      http.post("/api/discovery/sessions/disc-b38c6153/save-backlog", () => {
        saveCalled = true;
        return HttpResponse.json({
          item: savedItem,
          session: { ...BASE_SESSION, backlog_item_id: "bl-saved-101" },
        });
      }),
    );

    const user = userEvent.setup();
    renderSessionChat();

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Guardar en Backlog" })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Guardar en Backlog" }));

    await waitFor(() => {
      expect(saveCalled).toBe(true);
    });
    expect(screen.getByText(/Guardado en Backlog/i)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /Ver en Backlog/i });
    expect(link).toHaveAttribute("href", "/backlog/bl-saved-101");
  });

  it("renders // PROPUESTA DE DESGLOSE for latest_split and creates selected specs in Backlog", async () => {
    const splitSession: DiscoverySessionRecord = {
      ...BASE_SESSION,
      backlog_item_id: "bl-phase-9",
      latest_split: [
        {
          title: "Spec A: Esquema SQLite",
          summary: "Crear tablas base",
          details_md: "Detalles A",
          priority: "P0",
        },
        {
          title: "Spec B: Endpoints REST",
          summary: "Exponer API",
          details_md: "Detalles B",
          priority: "P1",
        },
        {
          title: "Spec C: Documentación",
          summary: "Notas finales",
          details_md: "Detalles C",
          priority: "P3",
        },
      ],
    };

    const receivedPayloads: ApplyDiscoverySplitBody[] = [];
    const phaseItem: BacklogItem = {
      item_id: "bl-phase-9",
      repo_alias: "alpha",
      repo_path: "/tmp/repo-alpha",
      parent_id: null,
      kind: "phase",
      title: "Fase 9",
      summary: "",
      details_md: "",
      priority: "P1",
      status: "OPEN",
      position: 0,
      discovery_session_id: splitSession.session_id,
      task_id: null,
      source_key: null,
      created_at: "2026-12-12T10:00:00Z",
      updated_at: "2026-12-12T10:00:00Z",
      task_status: null,
      discovery_status: "ACTIVE",
    };

    server.use(
      http.get("/api/discovery/sessions/disc-b38c6153", () =>
        HttpResponse.json({ session: splitSession }),
      ),
      http.get("/api/backlog", () => HttpResponse.json({ items: [phaseItem] })),
      http.post("/api/discovery/sessions/disc-b38c6153/apply-split", async ({ request }) => {
        receivedPayloads.push((await request.json()) as ApplyDiscoverySplitBody);
        return HttpResponse.json({
          phase: phaseItem,
          items: [
            { ...phaseItem, item_id: "bl-c1", parent_id: "bl-phase-9", kind: "feature", title: "Spec A: Esquema SQLite" },
            { ...phaseItem, item_id: "bl-c2", parent_id: "bl-phase-9", kind: "feature", title: "Spec B: Endpoints REST" },
          ],
          session: splitSession,
        });
      }),
    );

    const user = userEvent.setup();
    renderSessionChat();

    await waitFor(() => {
      expect(screen.getByText(/PROPUESTA DE DESGLOSE/i)).toBeInTheDocument();
    });

    expect(screen.getByRole("button", { name: "Crear 3 specs en Backlog" })).toBeInTheDocument();

    // Uncheck Spec C
    await user.click(screen.getByRole("checkbox", { name: /Spec C: Documentación/i }));
    const createBtn = screen.getByRole("button", { name: "Crear 2 specs en Backlog" });
    await user.click(createBtn);

    await waitFor(() => {
      expect(receivedPayloads).toHaveLength(1);
    });

    expect(receivedPayloads[0].proposals).toHaveLength(2);
    expect(receivedPayloads[0].proposals?.map((p) => p.title)).toEqual([
      "Spec A: Esquema SQLite",
      "Spec B: Endpoints REST",
    ]);
    expect(screen.getByText(/2 specs creadas en Backlog/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Ver fase en Backlog/i })).toHaveAttribute(
      "href",
      "/backlog/bl-phase-9",
    );
  });

  it("says that splitting a single item archives it", async () => {
    const original = { item_id: "bl-one", kind: "feature", title: "Original", status: "ARCHIVED" };
    server.use(
      http.get("/api/discovery/sessions/disc-b38c6153", () =>
        HttpResponse.json({
          session: {
            ...BASE_SESSION,
            backlog_item_id: "bl-one",
            backlog_item_kind: "feature",
            latest_split: [{ title: "Parte A", summary: "", details_md: "", priority: "P1" }],
          },
        }),
      ),
      http.get("/api/backlog", () => HttpResponse.json({ items: [] })),
      http.post("/api/discovery/sessions/disc-b38c6153/apply-split", () =>
        HttpResponse.json({ phase: original, items: [original], session: BASE_SESSION }),
      ),
    );
    const user = userEvent.setup();
    renderSessionChat();
    expect(await screen.findByText(/que queda archivada/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Crear 1 spec/ }));
    expect(await screen.findByRole("link", { name: "Ver ficha original" })).toHaveAttribute(
      "href",
      "/backlog/bl-one",
    );
  });

  it("hides factory launch for active phase Discovery sessions (by kind and fallback list)", async () => {
    const phaseSession: DiscoverySessionRecord = {
      ...BASE_SESSION,
      backlog_item_id: "bl-phase-3",
      backlog_item_kind: "phase",
    };
    server.use(
      http.get("/api/discovery/sessions/disc-b38c6153", () =>
        HttpResponse.json({ session: phaseSession }),
      ),
      http.get("/api/backlog", () => HttpResponse.json({ items: [] })),
    );

    renderSessionChat();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Guardar en Backlog" })).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Descartar" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Lanzar a fábrica" })).not.toBeInTheDocument();
    expect(screen.getByText(/Las fases se dividen en specs hijas/i)).toBeInTheDocument();
  });

  it("hides factory launch for phase Discovery via backlog phases fallback and renders historical CONFIRMED link", async () => {
    const phaseItem: BacklogItem = {
      item_id: "bl-phase-fallback",
      repo_alias: "alpha",
      repo_path: "/tmp/repo-alpha",
      parent_id: null,
      kind: "phase",
      title: "Bloque 3",
      summary: "",
      details_md: "",
      priority: "P0",
      status: "IN_DISCOVERY",
      position: 0,
      discovery_session_id: "disc-b38c6153",
      task_id: null,
      source_key: "phase-3",
      created_at: "2026-12-12T10:00:00Z",
      updated_at: "2026-12-12T10:00:00Z",
      task_status: null,
      discovery_status: "ACTIVE",
    };
    server.use(
      http.get("/api/discovery/sessions/disc-b38c6153", () =>
        HttpResponse.json({
          session: { ...BASE_SESSION, backlog_item_id: "bl-phase-fallback" },
        }),
      ),
      http.get("/api/backlog", () => HttpResponse.json({ items: [phaseItem] })),
    );

    renderSessionChat();
    await waitFor(() => {
      expect(screen.getByText(/Las fases se dividen en specs hijas/i)).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: "Lanzar a fábrica" })).not.toBeInTheDocument();

    // Historical CONFIRMED session shows task link without launch button
    server.use(
      http.get("/api/discovery/sessions/disc-hist", () =>
        HttpResponse.json({
          session: {
            ...BASE_SESSION,
            session_id: "disc-hist",
            status: "CONFIRMED",
            created_task_id: "task-hist-32",
            backlog_item_id: "bl-phase-fallback",
          },
        }),
      ),
    );
    renderSessionChat("disc-hist");
    await waitFor(() => {
      expect(screen.getByRole("link", { name: "Ver tarea" })).toHaveAttribute(
        "href",
        "/tasks/task-hist-32/thread",
      );
    });
    expect(screen.queryByRole("button", { name: "Lanzar a fábrica" })).not.toBeInTheDocument();
  });
});
