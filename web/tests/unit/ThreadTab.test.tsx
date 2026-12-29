import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import type {
  MetaResponse,
  StepRunRecord,
  TaskDetailResponse,
  TaskRecord,
} from "@/api/types";
import { TaskDetailLayout } from "@/features/task/TaskDetailLayout";
import { ThreadTab } from "@/features/task/ThreadTab";
import metaFixture from "../fixtures/api/meta.json";
import { server } from "./msw/server";

const META = metaFixture as unknown as MetaResponse;
const ACCEPTANCE_DISAGREEMENT = "Acceptance passed. Independent review needs a human decision.";

function makeTask(overrides: Partial<TaskRecord> = {}): TaskRecord {
  return {
    task_id: "task-thread-45",
    repo_path: "/tmp/repo-alpha",
    title: "Revisión legible en el hilo",
    status: "COMPLETED",
    current_stage: "risk_gate",
    paused_from_stage: null,
    retry_after: null,
    worktree_path: null,
    branch_name: null,
    error: null,
    total_input_tokens: 100,
    total_output_tokens: 50,
    total_cached_tokens: 0,
    total_cost_usd: 0.01,
    created_at: "2026-12-26T10:00:00Z",
    updated_at: "2026-12-26T10:05:00Z",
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

function makeStep(overrides: Partial<StepRunRecord> = {}): StepRunRecord {
  return {
    id: 10,
    task_id: "task-thread-45",
    stage_id: "build",
    role: "builder",
    runner: "opencode",
    model: "sonnet",
    attempt: 1,
    exit_code: 0,
    status: "success",
    duration_sec: 12.4,
    input_tokens: 100,
    output_tokens: 50,
    cached_tokens: 0,
    cost_usd: 0.01,
    summary: "Resumen de la etapa",
    error: null,
    created_at: "2026-12-26T10:01:00Z",
    handoff_text: null,
    has_full_output: false,
    output_char_count: null,
    summary_truncated: false,
    ...overrides,
  };
}

function makeDetail(
  task: TaskRecord,
  stepRuns: StepRunRecord[],
): TaskDetailResponse {
  return {
    task,
    step_runs: stepRuns,
    verification_evidence: null,
    pending_decision: null,
    artifacts: [],
    retry_diagnostics: null,
    approval_summary: null,
    merge_governance: null,
  };
}

function renderThread(detail: TaskDetailResponse) {
  const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
  queryClient.setDefaultOptions({
    queries: { retry: false },
    mutations: { retry: false },
  });
  server.use(
    http.get("/api/meta", () => HttpResponse.json(META)),
    http.get(`/api/tasks/${detail.task.task_id}`, () => HttpResponse.json(detail)),
  );
  const router = createMemoryRouter(
    [
      {
        path: "/tasks/:taskId",
        element: <TaskDetailLayout />,
        children: [{ path: "thread", element: <ThreadTab /> }],
      },
    ],
    { initialEntries: [`/tasks/${detail.task.task_id}/thread`] },
  );
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return queryClient;
}

describe("ThreadTab legible output review", () => {
  it("shows the text exactly as the agent wrote it when asked", async () => {
    const output = 'Resultado:\n\n[error]: build_failed\n\n{"a":"b\\.c"}';
    server.use(
      http.get("/api/tasks/:taskId/steps/:stepId/output", () =>
        HttpResponse.json({ step_id: 31, stage_id: "build", output, char_count: output.length }),
      ),
    );
    renderThread(makeDetail(makeTask(), [makeStep({ id: 31, has_full_output: true })]));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Ver detalle completo" }));
    await user.click(await screen.findByRole("button", { name: "Ver texto original" }));
    expect(screen.getByText(/build_failed/).textContent).toBe(output);
  });

  it("keeps the lines of a command as the console printed them", async () => {
    const task = makeTask();
    const output = "$ pytest -q\nexit_code: 1\n# not a title\nFAILED tests/a.py";
    server.use(
      http.get("/api/tasks/:taskId/steps/:stepId/output", () =>
        HttpResponse.json({ step_id: 30, stage_id: "check", output, char_count: output.length }),
      ),
    );
    renderThread(
      makeDetail(task, [
        makeStep({ id: 30, stage_id: "check", runner: "docker_checker", model: null, has_full_output: true }),
      ]),
    );
    await userEvent.setup().click(await screen.findByRole("button", { name: "Ver detalle completo" }));
    expect((await screen.findByText(/FAILED tests/)).textContent).toBe(output);
    expect(screen.queryByRole("heading", { name: "not a title" })).not.toBeInTheDocument();
  });

  it("warns about historical truncation without redundant button, and keeps short rows clean", async () => {
    const task = makeTask();
    renderThread(
      makeDetail(task, [
        makeStep({
          id: 10,
          stage_id: "spec",
          summary: "Resumen histórico recortado...",
          summary_truncated: true,
          has_full_output: false,
        }),
        makeStep({
          id: 11,
          stage_id: "build",
          summary: "Todo bien en la etapa corta",
          summary_truncated: false,
          has_full_output: false,
        }),
      ]),
    );

    const legacySummary = await screen.findByText("Resumen histórico recortado...");
    const legacyRow = legacySummary.closest("li");
    expect(legacyRow).not.toBeNull();
    expect(within(legacyRow as HTMLElement).getByText(/Recorte histórico/i)).toBeVisible();
    expect(
      within(legacyRow as HTMLElement).queryByRole("button", {
        name: /Ver detalle completo/i,
      }),
    ).toBeNull();

    const shortSummary = screen.getByText("Todo bien en la etapa corta");
    const shortRow = shortSummary.closest("li");
    expect(shortRow).not.toBeNull();
    expect(within(shortRow as HTMLElement).queryByText(/Recorte histórico/i)).toBeNull();
    expect(
      within(shortRow as HTMLElement).queryByRole("button", {
        name: /Ver detalle completo/i,
      }),
    ).toBeNull();
  });

  it("renders safe Markdown in step summaries and context brief with wrapping for long tokens", async () => {
    const longToken = "revision=" + "a1b2c3d4".repeat(20);
    const task = makeTask({
      context_brief: "## Contexto breve\n\n- punto uno\n- punto dos",
    });
    renderThread(
      makeDetail(task, [
        makeStep({
          id: 10,
          summary: `## Resumen de etapa\n\n**Resultado**: correcto con \`codigo\`\n\n${longToken}`,
        }),
      ]),
    );

    const summaryHeading = await screen.findByRole("heading", {
      name: "Resumen de etapa",
      level: 2,
    });
    expect(summaryHeading).toBeVisible();
    expect(screen.getByText("Resultado").tagName).toBe("STRONG");
    expect(screen.getByText("codigo").tagName).toBe("CODE");
    expect(
      screen.getByRole("heading", { name: "Contexto breve", level: 2 }),
    ).toBeVisible();
    expect(screen.getByText("punto uno").closest("ul")).not.toBeNull();
    const longTokenEl = screen.getByText(longToken);
    expect(longTokenEl.closest(".wrap-anywhere")).not.toBeNull();
  });

  it("renders acceptance review disagreement as Markdown", async () => {
    const task = makeTask({
      status: "AWAITING_APPROVAL",
      error: `${ACCEPTANCE_DISAGREEMENT}\n\n## Revisión humana\n\n**Falta** un caso de borde.`,
    });
    renderThread(makeDetail(task, []));

    expect(
      await screen.findByRole("heading", { name: "Revisión humana", level: 2 }),
    ).toBeVisible();
    expect(screen.getByText("Falta").tagName).toBe("STRONG");
  });

  it("loads full detail on demand showing Loading then Populated separated from the row summary", async () => {
    const user = userEvent.setup();
    const task = makeTask();
    let detailCalls = 0;
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.get(`/api/tasks/${task.task_id}/steps/20/output`, async () => {
        detailCalls += 1;
        await gate;
        return HttpResponse.json({
          step_id: 20,
          stage_id: "build",
          output:
            "## Detalle completo\n\nCRITERIO_AL_FINAL\n\n**negrita**\n\nrevision=" +
            "z9y8x7w6".repeat(20),
          char_count: 120,
        });
      }),
    );
    renderThread(
      makeDetail(task, [
        makeStep({
          id: 20,
          summary: "Resumen visible en la fila",
          has_full_output: true,
          output_char_count: 120,
        }),
      ]),
    );

    const summary = await screen.findByText("Resumen visible en la fila");
    expect(summary).toBeVisible();
    expect(screen.queryByText(/CRITERIO_AL_FINAL/)).toBeNull();
    expect(detailCalls).toBe(0);

    await user.click(screen.getByRole("button", { name: /Ver detalle completo/i }));
    expect(await screen.findByText(/Cargando detalle/)).toBeVisible();
    expect(detailCalls).toBe(1);

    await act(async () => {
      release();
    });

    expect(await screen.findByText("CRITERIO_AL_FINAL")).toBeVisible();
    expect(
      screen.getByRole("heading", { name: "Detalle completo", level: 2 }),
    ).toBeVisible();
    expect(screen.getByText("negrita").tagName).toBe("STRONG");
    expect(screen.getByText("Resumen visible en la fila")).toBeVisible();
    expect(
      screen
        .getByText("revision=" + "z9y8x7w6".repeat(20))
        .closest(".wrap-anywhere"),
    ).not.toBeNull();
  });

  it("shows Error with Reintentar and recovers to Populated on retry", async () => {
    const user = userEvent.setup();
    const task = makeTask();
    let calls = 0;
    server.use(
      http.get(`/api/tasks/${task.task_id}/steps/21/output`, () => {
        calls += 1;
        if (calls === 1) {
          return HttpResponse.json({ detail: "Fallo temporal del detalle" }, { status: 500 });
        }
        return HttpResponse.json({
          step_id: 21,
          stage_id: "build",
          output: "Contenido recuperado completo",
          char_count: 28,
        });
      }),
    );
    renderThread(
      makeDetail(task, [
        makeStep({
          id: 21,
          summary: "Resumen disponible",
          has_full_output: true,
          output_char_count: 28,
        }),
      ]),
    );

    await user.click(
      await screen.findByRole("button", { name: /Ver detalle completo/i }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /No se pudo cargar el detalle/i,
    );
    expect(screen.getByText("Fallo temporal del detalle")).toBeVisible();
    const retry = screen.getByRole("button", { name: "Reintentar" });
    expect(retry).toBeVisible();
    await user.click(retry);
    expect(await screen.findByText("Contenido recuperado completo")).toBeVisible();
    expect(calls).toBe(2);
  });

  it("shows Empty when the full detail has no output text", async () => {
    const user = userEvent.setup();
    const task = makeTask();
    server.use(
      http.get(`/api/tasks/${task.task_id}/steps/22/output`, () =>
        HttpResponse.json({
          step_id: 22,
          stage_id: "build",
          output: "",
          char_count: 0,
        }),
      ),
    );
    renderThread(
      makeDetail(task, [
        makeStep({
          id: 22,
          summary: "Resumen sin cuerpo",
          has_full_output: true,
          output_char_count: 0,
        }),
      ]),
    );

    await user.click(
      await screen.findByRole("button", { name: /Ver detalle completo/i }),
    );
    expect(await screen.findByText(/Sin salida completa/i)).toBeVisible();
  });

  it("labels each failed check cause from the server without inferring it from errors or position", async () => {
    const task = makeTask();
    const output = "$ pytest -q\nFAILED tests/test_a.py";
    server.use(
      http.get(`/api/tasks/${task.task_id}/steps/34/output`, () =>
        HttpResponse.json({
          step_id: 34,
          stage_id: "verify",
          output,
          char_count: output.length,
        }),
      ),
    );
    renderThread(
      makeDetail(task, [
        makeStep({
          id: 31,
          stage_id: "build",
          runner: "opencode",
          model: "m1",
          attempt: 1,
          exit_code: 127,
          status: "failure",
          error: "exit 127 connection refused",
        }),
        makeStep({
          id: 32,
          stage_id: "check",
          runner: "subprocess_checker",
          model: null,
          attempt: 1,
          exit_code: 127,
          status: "failure",
          failure_cause: "infrastructure",
          error: "bash: pytest: command not found",
        }),
        makeStep({
          id: 33,
          stage_id: "check",
          runner: "subprocess_checker",
          model: null,
          attempt: 2,
          exit_code: 0,
          status: "success",
          failure_cause: null,
          summary: "pytest y ruff en verde.",
        }),
        makeStep({
          id: 34,
          stage_id: "verify",
          runner: "docker_checker",
          model: null,
          attempt: 2,
          exit_code: 1,
          status: "failure",
          failure_cause: "checks",
          error: "1 failed",
          has_full_output: true,
          output_char_count: output.length,
        }),
        makeStep({
          id: 35,
          stage_id: "code_audit",
          role: "auditor",
          runner: "opencode",
          attempt: 1,
          exit_code: 1,
          status: "failure",
          failure_cause: null,
          error: "exit 127 checks failed",
        }),
      ]),
    );

    const infrastructureRow = (await screen.findByText("bash: pytest: command not found")).closest(
      "li",
    );
    const checksRow = screen.getByText("1 failed").closest("li");
    const successRow = screen.getByText("pytest y ruff en verde.").closest("li");
    const unrelatedRow = screen.getByText("exit 127 connection refused").closest("li");
    const auditRow = screen.getByText("exit 127 checks failed").closest("li");
    expect(infrastructureRow).not.toBeNull();
    expect(checksRow).not.toBeNull();
    expect(successRow).not.toBeNull();
    expect(unrelatedRow).not.toBeNull();
    expect(auditRow).not.toBeNull();

    expect(
      within(infrastructureRow as HTMLElement).getByText("Fallo del entorno"),
    ).toBeVisible();
    expect(
      within(infrastructureRow as HTMLElement).queryByText("Comprobación fallida"),
    ).toBeNull();
    expect(within(checksRow as HTMLElement).getByText("Comprobación fallida")).toBeVisible();
    expect(within(checksRow as HTMLElement).queryByText("Fallo del entorno")).toBeNull();
    expect(within(successRow as HTMLElement).queryByText(/Fallo del entorno|Comprobación fallida/)).toBeNull();
    expect(within(unrelatedRow as HTMLElement).queryByText(/Fallo del entorno|Comprobación fallida/)).toBeNull();
    expect(within(auditRow as HTMLElement).queryByText(/Fallo del entorno|Comprobación fallida/)).toBeNull();

    expect(within(infrastructureRow as HTMLElement).getByText("exit 127")).toBeVisible();
    expect(within(checksRow as HTMLElement).getByText(/intento 2/)).toBeVisible();
    expect(within(checksRow as HTMLElement).getByText("exit 1")).toBeVisible();

    await userEvent.setup().click(
      within(checksRow as HTMLElement).getByRole("button", { name: "Ver detalle completo" }),
    );
    expect(await screen.findByText(/FAILED tests\/test_a.py/)).toBeVisible();
  });
});
