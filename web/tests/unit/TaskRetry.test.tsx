import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import type {
  BacklogItem,
  MetaResponse,
  RetryTaskBody,
  TaskDetailResponse,
  TaskRecord,
} from "@/api/types";
import { BacklogView } from "@/features/backlog/BacklogView";
import { TaskDetailLayout } from "@/features/task/TaskDetailLayout";
import { getWorkflowStages } from "@/hooks/useMeta";
import { ThreadTab } from "@/features/task/ThreadTab";
import metaFixture from "../fixtures/api/meta.json";
import { makeDiagnostics, makePause } from "../fixtures/retryDiagnostics";
import { server } from "./msw/server";

const META = metaFixture as unknown as MetaResponse;

function makeFailedTask(overrides: Partial<TaskRecord> = {}): TaskRecord {
  return {
    task_id: "task-retry-ui-1",
    repo_path: "/tmp/repo-alpha",
    title: "Recuperar flujo fallido",
    status: "FAILED",
    current_stage: "code_audit",
    paused_from_stage: null,
    retry_after: null,
    worktree_path: "/tmp/wt/task-retry-ui-1",
    branch_name: "factory/task-retry-ui-1",
    error: "VERDICT: REQUEST_CHANGES\nFalta test de borde",
    total_input_tokens: 1500,
    total_output_tokens: 450,
    total_cached_tokens: 200,
    total_cost_usd: 0.04,
    created_at: "2026-12-15T10:00:00Z",
    updated_at: "2026-12-15T10:05:00Z",
    pr_url: null,
    context_brief: null,
    pause_after_spec: false,
    pending_decision_json: null,
    depends_on_task_id: null,
    workflow_name: "sdd",
    model_preset: null,
    role_overrides_json: null,
    verification_evidence_json: null,
    source_issue_number: null,
    source_issue_url: null,
    base_ref: "abc1234",
    parked_at: null,
    parked_reason: null,
    retry_state_json: null,
    verification_evidence: null,
    pending_decision: null,
    ...overrides,
  };
}

function renderTaskThread(taskId = "task-retry-ui-1") {
  const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
  queryClient.setDefaultOptions({
    queries: { retry: false },
    mutations: { retry: false },
  });
  const router = createMemoryRouter(
    [
      {
        path: "/tasks/:taskId",
        element: <TaskDetailLayout />,
        children: [{ path: "thread", element: <ThreadTab /> }],
      },
    ],
    { initialEntries: [`/tasks/${taskId}/thread`] },
  );
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { router, queryClient };
}

describe("Task retry & backlog decoupling UI", () => {
  it("renders recovery diagnostics, supports parking and atomic retry with stage and role overrides", async () => {
    let currentTask = makeFailedTask();
    let currentDiag = makeDiagnostics();
    let retryBody: RetryTaskBody | null = null;

    const buildDetail = (): TaskDetailResponse => ({
      task: currentTask,
      step_runs: [],
      verification_evidence: null,
      pending_decision: null,
      artifacts: [],
      retry_diagnostics: currentTask.status === "FAILED" ? currentDiag : null,
    });

    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/tasks/task-retry-ui-1", () => HttpResponse.json(buildDetail())),
      http.get("/api/tasks/task-retry-ui-1/retry-plan", () => HttpResponse.json(currentDiag)),
      http.post("/api/tasks/task-retry-ui-1/park", async () => {
        currentTask = makeFailedTask({
          parked_at: "2026-12-15T10:10:00Z",
          parked_reason: "Pospuesta desde kband",
        });
        currentDiag = makeDiagnostics({
          parked: true,
          parked_at: "2026-12-15T10:10:00Z",
          parked_reason: "Pospuesta desde kband",
        });
        return HttpResponse.json(buildDetail());
      }),
      http.post("/api/tasks/task-retry-ui-1/retry", async ({ request }) => {
        retryBody = (await request.json()) as RetryTaskBody;
        currentTask = makeFailedTask({
          status: "QUEUED",
          current_stage: retryBody.target_stage ?? "build",
          error: null,
          parked_at: null,
          parked_reason: null,
        });
        return HttpResponse.json(buildDetail());
      }),
    );

    const user = userEvent.setup();
    renderTaskThread();

    await waitFor(() => {
      expect(screen.getByText(/Fallo en code_audit/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/1 sin seguimiento/i)).toBeInTheDocument();
    expect(screen.getByText(/factory\/task-retry-ui-1/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Aparcar trabajo" }));
    await waitFor(() => {
      expect(screen.getByText(/Pospuesta · Recuperable/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Reintentar tarea" }));
    const dialog = screen.getByRole("dialog", { name: /Recuperar y reintentar tarea/i });
    expect(within(dialog).getByLabelText("Runner (builder)")).toBeInTheDocument();
    expect(within(dialog).queryByLabelText("Runner (worker)")).not.toBeInTheDocument();
    await user.click(within(dialog).getByRole("radio", { name: /Nueva auditoría independiente/i }));
    await user.type(within(dialog).getByLabelText(/Nota para el reintento/i), "Segunda opinión");
    await user.click(within(dialog).getByRole("button", { name: "Confirmar reintento" }));

    await waitFor(() => {
      expect(retryBody).toMatchObject({
        target_stage: "code_audit",
        note: "Segunda opinión",
        requested_by: "kband",
      });
    });
  });

  it("uses the task repository stages instead of another repository's reviewer", async () => {
    const odd = META.workflows.find((profile) => profile.name === "odd")!;
    const task = makeFailedTask({
      repo_path: META.repos[1].path, workflow_name: "odd", enable_refuter: true,
    });
    const retry = makeDiagnostics();
    const meta: MetaResponse = {
      ...META,
      repo_workflows: {
        beta: {
          default_workflow: "odd",
          workflows: [{ ...odd, stages: odd.stages?.filter((stage) => stage.id !== "review") }],
        },
      },
    };
    server.use(
      http.get("/api/meta", () => HttpResponse.json(meta)),
      http.get("/api/tasks/task-retry-ui-1", () => HttpResponse.json({
        task, step_runs: [], verification_evidence: null, pending_decision: null,
        artifacts: [], retry_diagnostics: retry,
      })),
      http.get("/api/tasks/task-retry-ui-1/retry-plan", () => HttpResponse.json(retry)),
    );
    const user = userEvent.setup();
    renderTaskThread();
    await user.click(await screen.findByRole("button", { name: "Reintentar tarea" }));
    expect(await screen.findByLabelText("Runner (worker)")).toBeInTheDocument();
    expect(screen.queryByLabelText("Runner (reviewer)")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Runner (refuter)")).not.toBeInTheDocument();
  });

  it("explains a review pause on the unified screen without asking for a number", async () => {
    const pause = makePause();
    let diag = makeDiagnostics({ pause });
    const parkReasons: unknown[] = [];
    const continues: unknown[] = [];
    const detail = () => ({
      task: makeFailedTask({ error: "Revisión en pausa" }),
      step_runs: [],
      verification_evidence: null,
      pending_decision: null,
      artifacts: [],
      call_budget: { used: 5, limit: 5, remaining: 0, uncertain: 0, reason: null, resume: "" },
      retry_diagnostics: diag,
    });
    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/tasks/task-retry-ui-1", () => HttpResponse.json(detail())),
      http.get("/api/tasks/task-retry-ui-1/retry-plan", () => HttpResponse.json(diag)),
      http.post("/api/tasks/task-retry-ui-1/park", async ({ request }) => {
        const body = (await request.json()) as { reason: string };
        parkReasons.push(body.reason);
        diag = makeDiagnostics({ pause, parked: true, parked_reason: body.reason });
        return HttpResponse.json(detail());
      }),
      http.post("/api/tasks/task-retry-ui-1/continue", async ({ request }) => {
        continues.push(await request.json());
        return HttpResponse.json({ detail: "La pausa 57 ya se resolvió." }, { status: 409 });
      }),
    );

    const user = userEvent.setup();
    renderTaskThread();
    const recovery = await screen.findByRole("region", { name: "Recuperación" });
    expect(within(recovery).getByText("En pausa en code_audit")).toBeVisible();
    expect(within(recovery).getByText(/Usadas: 5 de 5 llamadas/)).toBeVisible();
    expect(within(recovery).getByText(/Faltan: 0/)).toBeVisible();
    expect(screen.queryByLabelText("Correcciones permitidas")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Continuar o cambiar modelo/ })).not.toBeInTheDocument();
    for (const option of pause.options) {
      expect(within(recovery).getByText(option.description)).toBeVisible();
    }
    expect(screen.queryByRole("button", { name: /Aprobar/ })).not.toBeInTheDocument();

    await user.click(within(recovery).getByRole("button", { name: "Dejarla aquí" }));
    await waitFor(() => expect(parkReasons).toEqual(["Dejarla aquí desde kband"]));

    await user.click(within(recovery).getByRole("button", { name: "Continuar" }));
    expect(await within(recovery).findByRole("alert")).toHaveTextContent("ya se resolvió");
    expect(continues).toEqual([{ requested_by: "web:operator" }]);
  });

  it("uses the same pause screen for call budget and offers five more calls", async () => {
    const pause = makePause({
      kind: "call_budget",
      stage: "build",
      reasons: ["balance"],
      explanation: "Se agotó el límite de llamadas de la tarea.",
      rejections: 0,
      limit: 0,
      calls_used: 10,
      calls_limit: 10,
      calls_remaining: 0,
      calls_left: 0,
      options: [
        { id: "continue", label: "Continuar con 5 más", description: "Añade 5 llamadas y reanuda desde la etapa pendiente." },
        { id: "park", label: "Dejarla aquí", description: "Conserva el trabajo y deja la tarea en pausa." },
      ],
    });
    const diag = makeDiagnostics({ pause });
    const continues: unknown[] = [];
    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/tasks/task-retry-ui-1", () =>
        HttpResponse.json({
          task: makeFailedTask({ current_stage: "build", error: "Límite agotado" }),
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
          call_budget: { used: 10, limit: 10, remaining: 0, uncertain: 0, reason: "agotado", resume: "Continúa" },
          retry_diagnostics: diag,
        }),
      ),
      http.get("/api/tasks/task-retry-ui-1/retry-plan", () => HttpResponse.json(diag)),
      http.post("/api/tasks/task-retry-ui-1/continue", async ({ request }) => {
        continues.push(await request.json());
        return HttpResponse.json({
          task: makeFailedTask({ status: "QUEUED", current_stage: "build", error: null }),
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
          retry_diagnostics: null,
        });
      }),
    );
    const user = userEvent.setup();
    renderTaskThread();
    const recovery = await screen.findByRole("region", { name: "Recuperación" });
    expect(within(recovery).getByRole("button", { name: "Continuar con 5 más" })).toBeVisible();
    expect(within(recovery).getByRole("button", { name: "Dejarla aquí" })).toBeVisible();
    await user.click(within(recovery).getByRole("button", { name: "Continuar con 5 más" }));
    await waitFor(() => expect(continues).toEqual([{ requested_by: "web:operator" }]));
  });

  it("distinguishes QUEUED backlog item vs FAILED linked task and retries without duplicate task", async () => {
    const failedItem: BacklogItem = {
      item_id: "bl-fail-1",
      repo_alias: "alpha",
      repo_path: "/tmp/repo-alpha",
      parent_id: null,
      kind: "feature",
      title: "Spec recuperable",
      summary: "Resumen",
      details_md: "Detalles",
      priority: "P1",
      status: "QUEUED",
      position: 0,
      discovery_session_id: null,
      task_id: "task-retry-ui-1",
      source_key: null,
      created_at: "2026-12-15T10:00:00Z",
      updated_at: "2026-12-15T10:05:00Z",
      task_status: "FAILED",
      discovery_status: null,
    };

    const diag = makeDiagnostics();
    let retriedSameId = false;

    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/backlog", () => HttpResponse.json({ items: [failedItem] })),
      http.get("/api/backlog/bl-fail-1", () =>
        HttpResponse.json({
          item: {
            ...failedItem,
            task_status: retriedSameId ? "QUEUED" : "FAILED",
          },
          children: [],
          linked_task_diagnostics: retriedSameId ? null : diag,
        }),
      ),
      http.post("/api/tasks/task-retry-ui-1/retry", () => {
        retriedSameId = true;
        return HttpResponse.json({
          task: makeFailedTask({ status: "QUEUED", current_stage: "build", error: null }),
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
          retry_diagnostics: null,
        });
      }),
    );

    const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
    queryClient.setDefaultOptions({ queries: { retry: false }, mutations: { retry: false } });
    const router = createMemoryRouter(
      [
        { path: "/backlog", element: <BacklogView /> },
        { path: "/backlog/:itemId", element: <BacklogView /> },
      ],
      { initialEntries: ["/backlog/bl-fail-1"] },
    );

    const user = userEvent.setup();
    render(
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );

    const detail = await screen.findByRole("article", { name: "Spec recuperable" });
    expect(within(detail).getByText(/Tarea: Fallida/i)).toBeInTheDocument();
    expect(within(detail).getByText(/En cola/i)).toBeInTheDocument();
    expect(within(detail).queryByRole("button", { name: "Lanzar a fábrica" })).not.toBeInTheDocument();

    await user.click(within(detail).getByRole("button", { name: "Reintentar tarea" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Confirmar reintento" }));

    await waitFor(() => {
      expect(retriedSameId).toBe(true);
    });
  });

  it("explains structured audit rejection in plain language and collapses full technical report", async () => {
    const detailedReport = [
      "## Auditoría independiente — task-demo",
      "",
      "**Se requieren cambios.**",
      "",
      "1. **[CRITICAL] CA-1 · Resumen de un candidato anterior.**",
      "   `verification.py:1331` reutiliza el último build anterior.",
      "2. **[MAJOR] CA-4 · Faltan comprobaciones web.**",
      "   No figuran check:tokens ni Vitest en el recibo.",
      "",
      "VERDICT: REQUEST_CHANGES",
    ].join("\n");

    const task = makeFailedTask({ error: detailedReport });
    const diag = makeDiagnostics({
      failure_cause: "audit",
      failed_stage: "code_audit",
      failure_reason: detailedReport,
      recommended_reason: "El Auditor rechazó el candidato; reintenta build corrigiendo los puntos.",
    });

    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/tasks/task-retry-ui-1", () =>
        HttpResponse.json({
          task,
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
          retry_diagnostics: diag,
        }),
      ),
      http.get("/api/tasks/task-retry-ui-1/retry-plan", () => HttpResponse.json(diag)),
    );

    const user = userEvent.setup();
    renderTaskThread();

    const recovery = await screen.findByRole("region", { name: "Recuperación" });
    expect(within(recovery).getByText(/El Auditor independiente pidió cambios/i)).toBeVisible();
    expect(within(recovery).getByText(/Resumen de un candidato anterior/i)).toBeVisible();
    expect(within(recovery).getByText(/Faltan comprobaciones web/i)).toBeVisible();
    expect(within(recovery).getByText(/reintenta build corrigiendo los puntos/i)).toBeVisible();

    const detailsToggle = within(recovery).getByRole("button", {
      name: /Ver detalle técnico completo/i,
    });
    expect(detailsToggle).toHaveAttribute("aria-expanded", "false");
    expect(within(recovery).queryByText("VERDICT: REQUEST_CHANGES")).not.toBeInTheDocument();

    await user.click(detailsToggle);
    expect(detailsToggle).toHaveAttribute("aria-expanded", "true");
    expect(within(recovery).getByText(/VERDICT: REQUEST_CHANGES/)).toBeVisible();
  });

  it("explains failed check command in plain language without raw traceback overload", async () => {
    const checkError =
      "Command `npm --prefix web run typecheck` failed (exit_code=2):\nsrc/App.tsx(10,3): error TS2322";
    const task = makeFailedTask({
      current_stage: "check",
      error: checkError,
    });
    const diag = makeDiagnostics({
      failure_cause: "check",
      failed_stage: "check",
      failure_reason: checkError,
      recommended_reason: "Revisa el fallo de verificación en check antes de reintentar.",
    });

    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/tasks/task-retry-ui-1", () =>
        HttpResponse.json({
          task,
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
          retry_diagnostics: diag,
        }),
      ),
      http.get("/api/tasks/task-retry-ui-1/retry-plan", () => HttpResponse.json(diag)),
    );

    renderTaskThread();

    const recovery = await screen.findByRole("region", { name: "Recuperación" });
    expect(within(recovery).getByText(/Falló una comprobación automática/i)).toBeVisible();
    expect(within(recovery).getByText(/npm --prefix web run typecheck/)).toBeVisible();
  });

  it("caps extracted highlights at 3 even when numbered findings and failed commands appear together", async () => {
    const mixedError = [
      "1. Primer hallazgo importante.",
      "2. Segundo hallazgo importante.",
      "3. Tercer hallazgo importante.",
      "4. Cuarto hallazgo descartado.",
      "Command `npm --prefix web run lint` failed (exit_code=1):",
    ].join("\n");
    const task = makeFailedTask({ error: mixedError });
    const diag = makeDiagnostics({
      failure_cause: "audit",
      failed_stage: "code_audit",
      failure_reason: mixedError,
    });

    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/tasks/task-retry-ui-1", () =>
        HttpResponse.json({
          task,
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
          retry_diagnostics: diag,
        }),
      ),
      http.get("/api/tasks/task-retry-ui-1/retry-plan", () => HttpResponse.json(diag)),
    );

    renderTaskThread();

    const recovery = await screen.findByRole("region", { name: "Recuperación" });
    const items = within(recovery).getAllByRole("listitem");
    expect(items).toHaveLength(3);
  });

  it("allows resolving a FAILED task manually from ResolveTaskSheet and clears recovery section", async () => {
    const user = userEvent.setup();
    let currentTask = makeFailedTask();
    const diag = makeDiagnostics();
    let resolvePayload: Record<string, unknown> | null = null;

    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/tasks/task-retry-ui-1", () =>
        HttpResponse.json({
          task: currentTask,
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
          retry_diagnostics: currentTask.status === "FAILED" ? diag : null,
        }),
      ),
      http.get("/api/tasks/task-retry-ui-1/retry-plan", () => HttpResponse.json(diag)),
      http.post("/api/tasks/task-retry-ui-1/resolve", async ({ request }) => {
        resolvePayload = (await request.json()) as Record<string, unknown>;
        currentTask = makeFailedTask({
          status: "COMPLETED",
          current_stage: "risk_gate",
          worktree_path: null,
          error: null,
          pr_url: "https://github.com/acme/demo/commit/6da810d8",
        });
        const response: TaskDetailResponse = {
          task: currentTask,
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
          evidence_stale: false,
          retry_diagnostics: null,
          approval_summary: null,
        };
        return HttpResponse.json(response);
      }),
    );

    renderTaskThread();

    const recovery = await screen.findByRole("region", { name: "Recuperación" });
    await user.click(within(recovery).getByRole("button", { name: "Marcar resuelta" }));

    const dialog = await screen.findByRole("dialog", { name: "Marcar tarea como resuelta" });
    await user.type(
      within(dialog).getByLabelText("Commit de resolución (SHA o ref)"),
      "6da810d8",
    );
    await user.type(
      within(dialog).getByLabelText("Nota de resolución (opcional)"),
      "Resuelto en local en Spec 29.",
    );
    await user.click(within(dialog).getByRole("button", { name: "Confirmar resolución" }));

    await waitFor(() => {
      expect(resolvePayload).toEqual({
        commit_ref: "6da810d8",
        note: "Resuelto en local en Spec 29.",
        prune_worktree: true,
        requested_by: "kband",
      });
    });

    await waitFor(() => {
      expect(screen.queryByRole("region", { name: "Recuperación" })).not.toBeInTheDocument();
    });
  });

  it("renders recovery section and actions for CANCELLED tasks", async () => {
    const user = userEvent.setup();
    const cancelledTask = makeFailedTask({
      status: "CANCELLED",
      current_stage: "build",
      error: "Quota exhausted: stopped by user",
    });
    const diag = makeDiagnostics({
      task_status: "CANCELLED",
      failed_stage: "build",
      failure_cause: "agent",
      failure_reason: "Quota exhausted: stopped by user",
      recommended_stage: "build",
      recommended_reason: "",
    });
    let retried = false;

    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/tasks/task-retry-ui-1", () =>
        HttpResponse.json({
          task: retried ? makeFailedTask({ status: "QUEUED", error: null }) : cancelledTask,
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
          retry_diagnostics: retried ? null : diag,
        }),
      ),
      http.get("/api/tasks/task-retry-ui-1/retry-plan", () => HttpResponse.json(diag)),
      http.post("/api/tasks/task-retry-ui-1/retry", () => {
        retried = true;
        return HttpResponse.json({
          task: makeFailedTask({ status: "QUEUED", current_stage: "build", error: null }),
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
          retry_diagnostics: null,
        });
      }),
    );

    renderTaskThread();

    const recovery = await screen.findByRole("region", { name: "Recuperación" });
    expect(within(recovery).getByText(/Cancelada en build/i)).toBeVisible();
    expect(within(recovery).getByText(/se canceló pero conserva el trabajo/i)).toBeVisible();
    expect(within(recovery).getByText(/cambia de modelo/i)).toBeVisible();
    expect(within(recovery).getByRole("button", { name: "Marcar resuelta" })).toBeVisible();
    expect(within(recovery).getByRole("button", { name: "Aparcar trabajo" })).toBeVisible();
    await user.click(within(recovery).getByRole("button", { name: "Reintentar tarea" }));
    const dialog = screen.getByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Confirmar reintento" }));

    await waitFor(() => {
      expect(retried).toBe(true);
    });
  });

  it("explains hard quota exhaustion clearly with model-switch recovery guidance", async () => {
    const quotaError = "Quota exhausted (fail-fast for recovery): usage limit reached";
    const task = makeFailedTask({ current_stage: "build", error: quotaError });
    const diag = makeDiagnostics({
      failed_stage: "build",
      failure_cause: "agent",
      failure_reason: quotaError,
    });

    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/tasks/task-retry-ui-1", () =>
        HttpResponse.json({
          task,
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
          retry_diagnostics: diag,
        }),
      ),
      http.get("/api/tasks/task-retry-ui-1/retry-plan", () => HttpResponse.json(diag)),
    );

    renderTaskThread();

    const recovery = await screen.findByRole("region", { name: "Recuperación" });
    expect(within(recovery).getByText(/Se agotó la cuota del modelo/i)).toBeVisible();
    expect(within(recovery).getByText(/cambia de modelo/i)).toBeVisible();
  });

  it("exposes retry action on BacklogDetail for items linked to CANCELLED tasks", async () => {
    const cancelledItem: BacklogItem = {
      item_id: "bl-cancel-ui-1",
      repo_alias: "alpha",
      repo_path: "/tmp/repo-alpha",
      parent_id: null,
      kind: "feature",
      title: "Spec cancelada recuperable",
      summary: "Resumen",
      details_md: "Detalles",
      priority: "P1",
      status: "OPEN",
      position: 0,
      discovery_session_id: null,
      task_id: "task-retry-ui-1",
      source_key: null,
      created_at: "2026-12-15T10:00:00Z",
      updated_at: "2026-12-15T10:05:00Z",
      task_status: "CANCELLED",
      discovery_status: null,
    };
    const diag = makeDiagnostics({
      task_status: "CANCELLED",
      failed_stage: "build",
      failure_cause: "agent",
      failure_reason: "Quota loop stopped by user",
    });

    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.get("/api/backlog", () => HttpResponse.json({ items: [cancelledItem] })),
      http.get("/api/backlog/bl-cancel-ui-1", () =>
        HttpResponse.json({
          item: cancelledItem,
          children: [],
          linked_task_diagnostics: diag,
        }),
      ),
    );

    const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
    queryClient.setDefaultOptions({ queries: { retry: false }, mutations: { retry: false } });
    const router = createMemoryRouter(
      [
        { path: "/backlog", element: <BacklogView /> },
        { path: "/backlog/:itemId", element: <BacklogView /> },
      ],
      { initialEntries: ["/backlog/bl-cancel-ui-1"] },
    );

    render(
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );

    const detail = await screen.findByRole("article", { name: "Spec cancelada recuperable" });
    expect(within(detail).getByRole("button", { name: "Reintentar tarea" })).toBeVisible();
    expect(within(detail).queryByRole("button", { name: "Lanzar a fábrica" })).not.toBeInTheDocument();
    const diagHeading = within(detail).getByText(/Diagnóstico recuperable de la tarea/i);
    expect(diagHeading.className).toContain("text-signal-attention");
  });

  it.each([
    { workflow_name: "odd", enable_refuter: true, review: true },
    { workflow_name: "compass-odd", enable_refuter: false, review: true },
    { workflow_name: "odd-no-rdd", enable_refuter: true, review: false },
  ])("filters retry roles for $workflow_name", async ({ workflow_name, enable_refuter, review }) => {
    const oddItem = {
      item_id: "bl-odd-retry-1",
      repo_alias: "alpha",
      repo_path: "/tmp/repo-alpha",
      parent_id: null,
      kind: "feature" as const,
      title: "Spec ODD recuperable",
      summary: "Reintento con roles ODD",
      details_md: "",
      priority: "P1" as const,
      status: "IN_PROGRESS" as const,
      position: 0,
      source_key: null,
      discovery_session_id: null,
      discovery_status: null,
      task_id: "task-odd-retry-1",
      task_status: "FAILED" as const,
      created_at: "2026-12-20T10:00:00Z",
      updated_at: "2026-12-20T10:05:00Z",
    };
    const worker = { runner: "codex", model: "default" };
    const retries: RetryTaskBody[] = [];
    const diag = makeDiagnostics({
      task_id: "task-odd-retry-1",
      failed_stage: "review",
      workflow_name,
      enable_refuter,
      current_role_overrides: {
        worker,
        builder: { runner: "agy", model: "fast" },
        refuter: { runner: "opencode", model: "sonnet" },
      },
    });

    server.use(
      http.get("/api/meta", () => HttpResponse.json(META)),
      http.post("/api/tasks/task-odd-retry-1/retry", async ({ request }) => {
        retries.push((await request.json()) as RetryTaskBody);
        return HttpResponse.json({ detail: "Task already queued." }, { status: 409 });
      }),
      http.get("/api/backlog", () => HttpResponse.json({ items: [oddItem] })),
      http.get("/api/backlog/bl-odd-retry-1", () =>
        HttpResponse.json({
          item: oddItem,
          children: [],
          linked_task_diagnostics: diag,
        }),
      ),
    );

    const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
    queryClient.setDefaultOptions({ queries: { retry: false }, mutations: { retry: false } });
    const router = createMemoryRouter(
      [
        { path: "/backlog", element: <BacklogView /> },
        { path: "/backlog/:itemId", element: <BacklogView /> },
      ],
      { initialEntries: ["/backlog/bl-odd-retry-1"] },
    );
    const user = userEvent.setup();

    render(
      <QueryClientProvider client={queryClient}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );

    const detail = await screen.findByRole("article", { name: "Spec ODD recuperable" });
    await user.click(within(detail).getByRole("button", { name: "Reintentar tarea" }));
    const dialog = screen.getByRole("dialog", { name: /Recuperar y reintentar tarea/i });
    const roles = [
      "explorer", "worker", ...(review ? ["reviewer"] : []), "consolidator",
      ...(review && enable_refuter ? ["refuter"] : []),
    ];
    expect(within(dialog).getAllByLabelText(/^Runner \(/)).toHaveLength(roles.length);
    for (const role of roles) {
      expect(within(dialog).getByLabelText(`Runner (${role})`)).toBeInTheDocument();
    }
    await user.click(within(dialog).getByRole("button", { name: "Confirmar reintento" }));
    await waitFor(() => expect(retries[0]?.role_overrides).toEqual({
      worker,
      ...(review && enable_refuter ? { refuter: { runner: "opencode", model: "sonnet" } } : {}),
    }));
  });
});

it("uses the historical stages when a repository replaces odd.yaml", () => {
  const historical = META.workflows.find((wf) => wf.name === "odd")!;
  const meta = {
    ...META,
    workflows: META.workflows.map((wf) => wf.name === "odd" ? { ...wf, stages: [] } : wf),
    legacy_workflows: { "compass-odd": historical },
  };
  expect(getWorkflowStages("compass-odd", meta).map((stage) => stage.id)).toEqual([
    "explore", "implement", "verify", "review", "consolidate", "risk_gate",
  ]);
});
