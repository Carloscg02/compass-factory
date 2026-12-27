import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import type {
  BacklogItem,
  CreateBacklogItemBody,
  LaunchBacklogBody,
  MetaResponse,
  TaskRecord,
  UpdateBacklogItemBody,
} from "@/api/types";
import { BacklogView } from "@/features/backlog/BacklogView";
import metaFixture from "../fixtures/api/meta.json";
import tasksFixture from "../fixtures/api/tasks.json";
import contractFixture from "../fixtures/api/contract-preview.json";
import { server } from "./msw/server";

const META = metaFixture as unknown as MetaResponse;
const TASKS = (tasksFixture as unknown as { tasks: TaskRecord[] }).tasks;

function makeItem(overrides: Partial<BacklogItem> = {}): BacklogItem {
  return {
    item_id: "bl-feat-001",
    repo_alias: "alpha",
    repo_path: "/tmp/repo-alpha",
    parent_id: null,
    kind: "feature",
    title: "Endpoint de auditoría",
    summary: "Exponer eventos de auditoría",
    details_md: "## Requisitos\n- Endpoint GET solo lectura",
    priority: "P1",
    status: "OPEN",
    position: 0,
    discovery_session_id: null,
    task_id: null,
    source_key: null,
    created_at: "2026-12-12T10:00:00Z",
    updated_at: "2026-12-12T10:00:00Z",
    task_status: null,
    discovery_status: null,
    ...overrides,
  };
}

function renderBacklog(initialPath = "/backlog") {
  const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
  queryClient.setDefaultOptions({
    queries: { retry: false },
    mutations: { retry: false },
  });

  const router = createMemoryRouter(
    [
      { path: "/backlog", element: <BacklogView /> },
      { path: "/backlog/:itemId", element: <BacklogView /> },
      { path: "/discovery/:sessionId", element: <h1>Discovery Session View</h1> },
      { path: "/tasks/:taskId/thread", element: <h1>Task Thread View</h1> },
    ],
    { initialEntries: [initialPath] },
  );

  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );

  return { router, queryClient };
}

describe("BacklogView & BacklogDetail", () => {
  it("renders Loading, Error (with retry) and Empty states via QueryState", async () => {
    let failFirst = true;
    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/backlog", async () => {
        if (failFirst) {
          failFirst = false;
          await new Promise((r) => setTimeout(r, 30));
          return HttpResponse.json({ detail: "Backlog DB unavailable" }, { status: 500 });
        }
        return HttpResponse.json({ items: [] });
      }),
    );

    const user = userEvent.setup();
    renderBacklog("/backlog");

    expect(screen.getByRole("status", { name: /Cargando backlog/i })).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Backlog DB unavailable");
    });

    await user.click(screen.getByRole("button", { name: "Reintentar" }));

    await waitFor(() => {
      expect(screen.getByText(/Sin ítems en el backlog/i)).toBeInTheDocument();
    });
  });

  it("renders phases with children progress + standalone features and supports repo/status filters", async () => {
    const phase = makeItem({
      item_id: "bl-phase-1",
      kind: "phase",
      title: "Fase 4: Control Center",
      priority: "P0",
      status: "OPEN",
    });
    const childDone = makeItem({
      item_id: "bl-child-1",
      parent_id: "bl-phase-1",
      title: "Spec 13: Almacén",
      priority: "P1",
      status: "DONE",
      position: 0,
      task_id: "task-completed-004",
      task_status: "COMPLETED",
    });
    const childOpen = makeItem({
      item_id: "bl-child-2",
      parent_id: "bl-phase-1",
      title: "Spec 17: Backlog",
      priority: "P1",
      status: "OPEN",
      position: 1,
    });
    const standalone = makeItem({
      item_id: "bl-feat-2",
      repo_alias: "beta",
      repo_path: "/tmp/repo-beta",
      title: "Reintento de tareas FAILED",
      priority: "P2",
      status: "IN_DISCOVERY",
      discovery_session_id: "disc-99",
      discovery_status: "ACTIVE",
    });

    const requestedRepos: string[] = [];
    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/backlog", ({ request }) => {
        const url = new URL(request.url);
        const repo = url.searchParams.get("repo") ?? "";
        requestedRepos.push(repo);
        const all = [phase, childDone, childOpen, standalone];
        const filtered = repo ? all.filter((i) => i.repo_alias === repo) : all;
        return HttpResponse.json({ items: filtered });
      }),
    );

    const user = userEvent.setup();
    renderBacklog("/backlog");

    await waitFor(() => {
      expect(screen.getByText("Fase 4: Control Center")).toBeInTheDocument();
    });

    expect(screen.getByText("1/2")).toBeInTheDocument();
    expect(screen.getByText("Spec 13: Almacén")).toBeInTheDocument();
    expect(screen.getByText("Spec 17: Backlog")).toBeInTheDocument();
    expect(screen.getByText("Reintento de tareas FAILED")).toBeInTheDocument();

    const phasesList = screen.getByRole("list", { name: "Fases de backlog" });
    const directChildren = Array.from(phasesList.children);
    expect(directChildren.length).toBe(3);
    expect(directChildren.every((el) => el.tagName === "LI")).toBe(true);

    // Filter by status: En curso -> shows standalone IN_DISCOVERY, hides OPEN-only standalone
    await user.click(screen.getByRole("radio", { name: "En curso" }));
    expect(screen.getByText("Reintento de tareas FAILED")).toBeInTheDocument();
    expect(screen.queryByText("Spec 17: Backlog")).not.toBeInTheDocument();

    // Back to Todas, then filter by repo alpha
    await user.click(screen.getByRole("radio", { name: "Todas" }));
    await user.selectOptions(screen.getByLabelText("Filtrar por repositorio"), "alpha");

    await waitFor(() => {
      expect(requestedRepos).toContain("alpha");
    });
    expect(screen.queryByText("Reintento de tareas FAILED")).not.toBeInTheDocument();
    expect(screen.getByText("Fase 4: Control Center")).toBeInTheDocument();
  });

  it("creates, edits details_md, imports backlog.md and deletes with confirmation sheet", async () => {
    const items: BacklogItem[] = [];
    let createdPayload: CreateBacklogItemBody | null = null;
    let updatedPayload: UpdateBacklogItemBody | null = null;
    let importedRepo: string | null = null;

    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/backlog", () => HttpResponse.json({ items })),
      http.post("/api/backlog", async ({ request }) => {
        createdPayload = (await request.json()) as CreateBacklogItemBody;
        const created = makeItem({
          item_id: "bl-created-1",
          repo_alias: createdPayload.repo_alias,
          kind: createdPayload.kind ?? "feature",
          title: createdPayload.title,
          summary: createdPayload.summary ?? "",
          details_md: createdPayload.details_md ?? "",
          priority: createdPayload.priority ?? "P2",
        });
        items.push(created);
        return HttpResponse.json({ item: created, children: [] }, { status: 201 });
      }),
      http.get("/api/backlog/:itemId", ({ params }) => {
        const found = items.find((i) => i.item_id === params.itemId);
        if (!found) return HttpResponse.json({ detail: "Not found" }, { status: 404 });
        return HttpResponse.json({ item: found, children: [] });
      }),
      http.patch("/api/backlog/:itemId", async ({ params, request }) => {
        updatedPayload = (await request.json()) as UpdateBacklogItemBody;
        const idx = items.findIndex((i) => i.item_id === params.itemId);
        items[idx] = { ...items[idx], ...updatedPayload };
        return HttpResponse.json({ item: items[idx], children: [] });
      }),
      http.delete("/api/backlog/:itemId", ({ params }) => {
        const idx = items.findIndex((i) => i.item_id === params.itemId);
        if (idx >= 0) items.splice(idx, 1);
        return HttpResponse.json({ item_id: String(params.itemId), deleted_count: 1 });
      }),
      http.post("/api/backlog/import", async ({ request }) => {
        const body = (await request.json()) as { repo_alias: string };
        importedRepo = body.repo_alias;
        return HttpResponse.json({
          repo_alias: body.repo_alias,
          file_path: "docs/brain/backlog.md",
          scanned: 3,
          created: 2,
          skipped_existing: 1,
          items: [],
        });
      }),
    );

    const user = userEvent.setup();
    const { router } = renderBacklog("/backlog");

    await waitFor(() => {
      expect(screen.getByText(/Sin ítems en el backlog/i)).toBeInTheDocument();
    });

    // Select repo alpha to enable Importar backlog.md
    await user.selectOptions(screen.getByLabelText("Filtrar por repositorio"), "alpha");
    await user.click(screen.getByRole("button", { name: /Importar backlog\.md/i }));
    await waitFor(() => {
      expect(importedRepo).toBe("alpha");
    });
    expect(screen.getByText(/2 creados/i)).toBeInTheDocument();

    // Create item via + Nueva idea
    await user.click(screen.getAllByRole("button", { name: /Nueva idea/i })[0]);
    const dialog = screen.getByRole("dialog");
    await user.type(within(dialog).getByLabelText("Título"), "Nueva spec de métricas");
    await user.selectOptions(within(dialog).getByLabelText("Prioridad"), "P0");
    await user.type(within(dialog).getByLabelText("Resumen"), "Resumen breve");
    await user.type(within(dialog).getByLabelText("Detalles (Markdown)"), "Criterio inicial");
    await user.click(within(dialog).getByRole("button", { name: "Crear ítem" }));

    await waitFor(() => {
      expect(createdPayload).toMatchObject({
        repo_alias: "alpha",
        title: "Nueva spec de métricas",
        priority: "P0",
        summary: "Resumen breve",
        details_md: "Criterio inicial",
      });
    });

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/backlog/bl-created-1");
    });

    // Edit details_md
    await user.click(await screen.findByRole("button", { name: "Editar" }));
    const editDialog = screen.getByRole("dialog");
    const detailsBox = within(editDialog).getByLabelText("Detalles (Markdown)");
    await user.clear(detailsBox);
    await user.type(detailsBox, "Criterio actualizado en Markdown");
    await user.click(within(editDialog).getByRole("button", { name: "Guardar cambios" }));

    await waitFor(() => {
      expect(updatedPayload?.details_md).toBe("Criterio actualizado en Markdown");
    });
    expect(screen.getByText("Criterio actualizado en Markdown")).toBeInTheDocument();

    // Delete with confirmation Sheet
    await user.click(screen.getByRole("button", { name: "Eliminar" }));
    const deleteDialog = screen.getByRole("dialog");
    await user.click(within(deleteDialog).getByRole("button", { name: "Confirmar eliminación" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/backlog");
    });
  });

  it("supports Discuss in Discovery and Launch to factory with workflow, preset and depends_on preselected", async () => {
    const phase = makeItem({
      item_id: "bl-phase-1",
      kind: "phase",
      title: "Fase 4",
    });
    const siblingPrev = makeItem({
      item_id: "bl-child-1",
      parent_id: "bl-phase-1",
      title: "Spec previa",
      position: 0,
      status: "QUEUED",
      task_id: "task-completed-004",
      task_status: "COMPLETED",
    });
    const childTarget = makeItem({
      item_id: "bl-child-2",
      parent_id: "bl-phase-1",
      title: "Spec siguiente",
      position: 1,
      status: "OPEN",
    });

    let launchBody: LaunchBacklogBody | null = null;
    server.use(
      http.get("/api/meta", () => HttpResponse.json({
        ...META,
        repo_workflows: {
          alpha: {
            default_workflow: "sdd",
            workflows: META.workflows.map((profile) => ({
              ...profile,
              stages: profile.stages?.map((stage) => ({ ...stage, refuter_role: null })),
            })),
          },
        },
      })),
      http.get("/api/tasks", () => HttpResponse.json({ tasks: TASKS })),
      http.get("/api/backlog", () => HttpResponse.json({ items: [phase, siblingPrev, childTarget] })),
      http.get("/api/backlog/bl-child-2", () =>
        HttpResponse.json({ item: childTarget, children: [] }),
      ),
      http.get("/api/backlog/bl-phase-1", () =>
        HttpResponse.json({ item: phase, children: [siblingPrev, childTarget] }),
      ),
      http.post("/api/backlog/bl-child-2/discuss", () =>
        HttpResponse.json({
          item: { ...childTarget, status: "IN_DISCOVERY", discovery_session_id: "disc-new-1" },
          session: {
            session_id: "disc-new-1",
            chat_id: 0,
            repo_alias: "alpha",
            repo_path: "/tmp/repo-alpha",
            initial_idea: "Spec siguiente",
            status: "ACTIVE",
            turns: [],
            latest_brief: null,
            created_task_id: null,
            backlog_item_id: "bl-child-2",
            latest_split: [],
            total_input_tokens: 0,
            total_output_tokens: 0,
            total_cached_tokens: 0,
            total_cost_usd: 0,
            created_at: "2026-12-12T10:00:00Z",
            updated_at: "2026-12-12T10:00:00Z",
          },
          reply: "Hola, revisemos Spec siguiente.",
        }),
      ),
      http.post("/api/contracts/preview", () => HttpResponse.json(contractFixture)),
      http.post("/api/backlog/bl-child-2/launch", async ({ request }) => {
        launchBody = (await request.json()) as LaunchBacklogBody;
        return HttpResponse.json({
          item: { ...childTarget, status: "QUEUED", task_id: "task-launched-99" },
          task: {
            ...TASKS[0],
            task_id: "task-launched-99",
            title: "Spec siguiente",
            status: "QUEUED",
          },
        });
      }),
    );

    const user = userEvent.setup();
    const { router } = renderBacklog("/backlog/bl-child-2");

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 2, name: "Spec siguiente" })).toBeInTheDocument();
    });

    // Launch to factory with workflow/preset/depends_on
    await user.click(screen.getByRole("button", { name: "Lanzar a fábrica" }));
    const launchDialog = screen.getByRole("dialog");
    await within(launchDialog).findByText("Listo para lanzar");
    await user.click(within(launchDialog).getByRole("button", { name: "Opciones de ejecución" }));
    const dependsSelect = within(launchDialog).getByLabelText(/Depende de/i) as HTMLSelectElement;
    expect(dependsSelect.value).toBe("task-completed-004");

    await user.selectOptions(within(launchDialog).getByLabelText("Workflow"), "odd");
    expect(within(launchDialog).queryByRole("switch", { name: /Refutación adversarial/ }))
      .not.toBeInTheDocument();
    await user.selectOptions(within(launchDialog).getByLabelText("Preset de modelo"), "balanced");
    await user.click(within(launchDialog).getByRole("switch", { name: /Pausar tras explore/i }));
    await user.click(within(launchDialog).getByRole("button", { name: "Lanzar" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/tasks/task-launched-99/thread");
    });
    expect(launchBody).toEqual({
      workflow_name: "odd",
      model_preset: "balanced",
      role_overrides: null,
      pause_after_spec: true,
      depends_on_task_id: "task-completed-004",
      contract: expect.objectContaining({ digest: "d1", source_rev: "r1", confirm: true }),
    });

    // Also test Discuss in Discovery on a fresh mount
    const { router: router2 } = renderBacklog("/backlog/bl-child-2");
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Discutir en Discovery" })).toBeInTheDocument();
    });
    await user.click(screen.getByRole("button", { name: "Discutir en Discovery" }));
    await waitFor(() => {
      expect(router2.state.location.pathname).toBe("/discovery/disc-new-1");
    });
  });

  it("hides Lanzar a fábrica when discovery_status is CONFIRMED even if task_id is missing", async () => {
    const unlinkedConfirmed = makeItem({
      item_id: "bl-confirmed-unlinked",
      title: "3.2a · Ficha sin vínculo",
      status: "IN_DISCOVERY",
      task_id: null,
      task_status: null,
      discovery_session_id: "disc-hist-32",
      discovery_status: "CONFIRMED",
    });
    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/backlog", () => HttpResponse.json({ items: [unlinkedConfirmed] })),
      http.get("/api/backlog/bl-confirmed-unlinked", () =>
        HttpResponse.json({ item: unlinkedConfirmed, children: [] }),
      ),
    );

    renderBacklog("/backlog/bl-confirmed-unlinked");
    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 2, name: "3.2a · Ficha sin vínculo" })).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: "Lanzar a fábrica" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Discutir en Discovery" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Ver Discovery \(CONFIRMED\)/i })).toHaveAttribute(
      "href",
      "/discovery/disc-hist-32",
    );
  });

  it("displays import conflicts with keys, fields, and links to detail", async () => {
    const item = makeItem({
      item_id: "bl-conflict-1",
      source_key: "importacion-conserva-ediciones",
      title: "Conservar ediciones locales",
      details_md: "Texto local de kband.",
    });
    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/backlog", () => HttpResponse.json({ items: [item] })),
      http.get("/api/backlog/bl-conflict-1", () => HttpResponse.json({ item, children: [] })),
      http.post("/api/backlog/import", () =>
        HttpResponse.json({
          repo_alias: "alpha",
          file_path: "docs/brain/backlog.md",
          scanned: 1,
          created: 0,
          updated: 0,
          skipped_existing: 1,
          conflicted: 1,
          conflicts: [
            {
              item_id: "bl-conflict-1",
              source_key: "importacion-conserva-ediciones",
              title: "Conservar ediciones locales",
              fields: ["title", "details_md"],
            },
          ],
          items: [],
        }),
      ),
    );

    const user = userEvent.setup();
    renderBacklog("/backlog");
    await waitFor(() => {
      expect(screen.getByRole("option", { name: "alpha" })).toBeInTheDocument();
    });
    await user.selectOptions(screen.getByLabelText("Filtrar por repositorio"), "alpha");
    await user.click(screen.getByRole("button", { name: /Importar backlog\.md/i }));
    await waitFor(() => {
      expect(screen.getByText(/1 con conflicto/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/title, details_md/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "importacion-conserva-ediciones" })).toHaveAttribute(
      "href",
      "/backlog/bl-conflict-1",
    );
  });
});
