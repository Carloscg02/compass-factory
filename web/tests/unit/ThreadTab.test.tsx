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

function makeDeliveryDetail(
  task: TaskRecord,
  stepRuns: StepRunRecord[],
): TaskDetailResponse {
  return {
    ...makeDetail(task, stepRuns),
    evidence_stale: false,
    verification_evidence: {
      stage_id: "verify",
      attempt: 1,
      candidate_digest: "ab".repeat(32),
      checks: [],
      all_checks_passed: true,
      tampering: {
        flagged: false,
        deleted_test_files: [],
        modified_test_files: [],
        added_skip_markers: [],
        modified_check_configs: [],
        reasons: [],
      },
      risk_level: null,
      triggered_risk_rules: [],
      exception_summary: null,
      artifacts: [],
      recorded_at: "2026-12-26T10:05:00Z",
      evidence_stale: false,
    },
    approval_summary: {
      change_summary: "Entrega consolidada del límite único de llamadas.",
      change_summary_missing: false,
      risk_level: "low_risk",
      risk_label: "Riesgo bajo",
      risk_rules: [],
      checks: {
        total: 6,
        passed_count: 6,
        failed_count: 0,
        passed_commands: ["pytest -q"],
        failed_commands: [],
        summary: "6/6 comprobaciones superadas",
      },
      tampering_flagged: false,
      tampering_audit: null,
    },
  };
}

function renderThread(
  detail: TaskDetailResponse,
  additionalDetails: TaskDetailResponse[] = [],
) {
  const queryClient = createAppQueryClient({ onUnauthorized: vi.fn() });
  queryClient.setDefaultOptions({
    queries: { retry: false },
    mutations: { retry: false },
  });
  const details = [detail, ...additionalDetails];
  server.use(
    http.get("/api/meta", () => HttpResponse.json(META)),
    ...details.map((entry) =>
      http.get(`/api/tasks/${entry.task.task_id}`, () => HttpResponse.json(entry)),
    ),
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
  return { queryClient, router };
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

  it("collapses long context briefs and groups internal and superseded steps by default", async () => {
    const task = makeTask({
      context_brief: Array.from({ length: 9 }, (_, index) => `Linea ${index + 1}`).join("\n"),
    });
    const output = "$ pytest -q\nDETALLE_REINTENTO_VISIBLE";
    server.use(
      http.get(`/api/tasks/${task.task_id}/steps/51/output`, () =>
        HttpResponse.json({
          step_id: 51,
          stage_id: "check",
          output,
          char_count: output.length,
        }),
      ),
    );
    renderThread(
      makeDetail(task, [
        makeStep({
          id: 50,
          stage_id: "early_feedback",
          role: null,
          runner: "early_feedback",
          summary: "feedback interno mecánico",
        }),
        makeStep({
          id: 51,
          stage_id: "check",
          role: null,
          runner: "docker_checker",
          model: null,
          status: "failure",
          exit_code: 1,
          failure_cause: "infrastructure",
          error: "bash: pytest: command not found",
          has_full_output: true,
          output_char_count: output.length,
        }),
        makeStep({
          id: 52,
          stage_id: "check",
          role: null,
          runner: "docker_checker",
          model: null,
          attempt: 2,
          status: "success",
          exit_code: 0,
          summary: "pytest y ruff en verde.",
        }),
      ]),
    );
    const user = userEvent.setup();

    expect(screen.queryByText("Linea 1")).toBeNull();
    const contextToggle = await screen.findByRole("button", {
      name: "Ver contexto del encargo",
    });
    expect(contextToggle).toHaveAttribute("aria-expanded", "false");
    await user.click(contextToggle);
    expect(await screen.findByText(/Linea 1/)).toBeVisible();

    expect(screen.queryByText("feedback interno mecánico")).toBeNull();
    const internalToggle = screen.getByRole("button", { name: "Actividad interna (1)" });
    expect(internalToggle).toHaveAttribute("aria-expanded", "false");
    await user.click(internalToggle);
    expect(await screen.findByText("feedback interno mecánico")).toBeVisible();

    const mainList = screen.getByRole("list", { name: "Historial de etapas" });
    expect(within(mainList).getAllByRole("listitem")).toHaveLength(1);
    expect(screen.queryByText("bash: pytest: command not found")).toBeNull();

    const retriesToggle = screen.getByRole("button", {
      name: "Reintentos anteriores superados (1)",
    });
    expect(retriesToggle).toHaveAttribute("aria-expanded", "false");
    await user.click(retriesToggle);
    const retryRow = (await screen.findByText("bash: pytest: command not found")).closest("li");
    expect(retryRow).not.toBeNull();
    expect(within(retryRow as HTMLElement).getByText("Fallo del entorno")).toBeVisible();
    await user.click(
      within(retryRow as HTMLElement).getByRole("button", { name: "Ver detalle completo" }),
    );
    expect(await screen.findByText(/DETALLE_REINTENTO_VISIBLE/)).toBeVisible();
  });

  it("renders AUDIT_V1 structured and keeps the raw toggle", async () => {
    const auditOutput = [
      "AUDIT_V1: " +
        JSON.stringify({
          blockers: [],
          verified: [
            {
              scenario: "budget-limit-default-10",
              location: "src/core/budget.py:42",
              observed: "DEFAULT_MAX_ORDER_CALLS = 10",
              evidence: "budget-limit-default-10 => El valor por defecto quedó fijado en 10.",
            },
          ],
          suggestions: ["Separar el helper de serialización."],
        }),
      "VERDICT: APPROVED",
    ].join("\n");
    const task = makeTask();
    server.use(
      http.get(`/api/tasks/${task.task_id}/steps/40/output`, () =>
        HttpResponse.json({
          step_id: 40,
          stage_id: "review",
          output: auditOutput,
          char_count: auditOutput.length,
        }),
      ),
    );
    renderThread(
      makeDetail(task, [
        makeStep({
          id: 40,
          stage_id: "review",
          role: "reviewer",
          runner: "opencode",
          summary: "VERDICT: APPROVED",
          has_full_output: true,
          output_char_count: auditOutput.length,
        }),
      ]),
    );
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Ver detalle completo" }));
    expect(await screen.findByText("APPROVED")).toBeVisible();
    expect(screen.getByText("Bloqueantes 0")).toBeVisible();
    expect(screen.getByText("Verificados 1")).toBeVisible();
    expect(screen.getByText("budget-limit-default-10")).toBeVisible();
    expect(screen.queryByText(/"blockers"/)).toBeNull();

    await user.click(screen.getByRole("button", { name: "Ver texto original" }));
    expect(await screen.findByText(/"blockers"/)).toBeVisible();
  });

  it("falls back to the existing text rendering when AUDIT_V1 is invalid", async () => {
    const task = makeTask();
    const rawOutput = 'AUDIT_V1: {broken\nVERDICT: APPROVED';
    server.use(
      http.get(`/api/tasks/${task.task_id}/steps/41/output`, () =>
        HttpResponse.json({
          step_id: 41,
          stage_id: "review",
          output: rawOutput,
          char_count: rawOutput.length,
        }),
      ),
    );
    renderThread(
      makeDetail(task, [
        makeStep({
          id: 41,
          stage_id: "review",
          role: "reviewer",
          runner: "opencode",
          summary: "VERDICT: APPROVED",
          has_full_output: true,
          output_char_count: rawOutput.length,
        }),
      ]),
    );
    await userEvent.setup().click(
      await screen.findByRole("button", { name: "Ver detalle completo" }),
    );
    expect(await screen.findByText(/broken/)).toBeVisible();
    expect(screen.queryByText("Veredicto")).toBeNull();
  });

  it("shows DeliverySummary with change, checks, audit verdict, PR link and quick links on COMPLETED tasks", async () => {
    const task = makeTask({
      status: "COMPLETED",
      pr_url: "https://github.com/org/repo/pull/12",
    });
    const detail: TaskDetailResponse = {
      ...makeDetail(task, []),
      evidence_stale: false,
      verification_evidence: {
        stage_id: "verify",
        attempt: 1,
        candidate_digest: "ab".repeat(32),
        checks: [],
        all_checks_passed: true,
        tampering: {
          flagged: false,
          deleted_test_files: [],
          modified_test_files: [],
          added_skip_markers: [],
          modified_check_configs: [],
          reasons: [],
        },
        risk_level: null,
        triggered_risk_rules: [],
        exception_summary: null,
        artifacts: [],
        recorded_at: "2026-12-26T10:05:00Z",
        evidence_stale: false,
      },
      approval_summary: {
        change_summary: "Entrega consolidada del límite único de llamadas.",
        change_summary_missing: false,
        risk_level: "low_risk",
        risk_label: "Riesgo bajo",
        risk_rules: [],
        checks: {
          total: 6,
          passed_count: 6,
          failed_count: 0,
          passed_commands: ["pytest -q"],
          failed_commands: [],
          summary: "6/6 comprobaciones superadas",
        },
        tampering_flagged: false,
        tampering_audit: {
          status: "approved",
          label: "Candidato aprobado por el Auditor",
          detail: "Sin bloqueantes.",
          stage_id: "review",
          attempt: 2,
          recorded_at: "2026-12-26T10:04:00Z",
        },
      },
    };
    renderThread(detail);

    const delivery = within(
      await screen.findByRole("region", { name: "Resumen de entrega" }),
    );
    expect(
      delivery.getByText("Entrega consolidada del límite único de llamadas."),
    ).toBeVisible();
    expect(delivery.getByText("6/6 comprobaciones superadas")).toBeVisible();
    expect(delivery.getByText("Candidato aprobado por el Auditor")).toBeVisible();
    const prLink = delivery.getByRole("link", { name: "PR #12" });
    expect(prLink).toHaveAttribute("href", "https://github.com/org/repo/pull/12");
    expect(prLink).toHaveAttribute("target", "_blank");
    expect(prLink).toHaveAttribute("rel", "noopener noreferrer");
    expect(delivery.getByRole("link", { name: "Evidencias" })).toHaveAttribute(
      "href",
      "/tasks/task-thread-45/evidence",
    );
    expect(delivery.getByRole("link", { name: "Diff" })).toHaveAttribute(
      "href",
      "/tasks/task-thread-45/diff",
    );
  });

  it.each([
    ["stale", { evidence_stale: true, digest: "ab".repeat(32), suffix: "(histórico)" }],
    ["unknown", { evidence_stale: undefined, digest: "ab".repeat(32), suffix: "(vigencia no confirmada)" }],
    ["historical", { evidence_stale: false, digest: null, suffix: "(histórico sin huella)" }],
  ] as const)(
    "never shows passing checks or favorable auditor verdict in DeliverySummary when evidence is %s",
    async (_label, config) => {
      const task = makeTask({
        status: "COMPLETED",
        pr_url: "https://github.com/org/repo/pull/12",
      });
      const detail: TaskDetailResponse = {
        ...makeDetail(task, [
          makeStep({
            id: 50,
            stage_id: "review",
            role: "reviewer",
            summary: "VERDICT: APPROVED",
          }),
        ]),
        evidence_stale: config.evidence_stale,
        verification_evidence: {
          stage_id: "verify",
          attempt: 1,
          candidate_digest: config.digest,
          checks: [],
          all_checks_passed: true,
          tampering: {
            flagged: false,
            deleted_test_files: [],
            modified_test_files: [],
            added_skip_markers: [],
            modified_check_configs: [],
            reasons: [],
          },
          risk_level: null,
          triggered_risk_rules: [],
          exception_summary: null,
          artifacts: [],
          recorded_at: "2026-12-26T10:05:00Z",
          evidence_stale: config.evidence_stale === true,
        },
        approval_summary: {
          change_summary: "Entrega consolidada.",
          change_summary_missing: false,
          risk_level: "low_risk",
          risk_label: "Riesgo bajo",
          risk_rules: [],
          checks: {
            total: 6,
            passed_count: 6,
            failed_count: 0,
            passed_commands: ["pytest -q"],
            failed_commands: [],
            summary: "6/6 comprobaciones superadas",
          },
          tampering_flagged: false,
          tampering_audit: {
            status: "approved",
            label: "Candidato aprobado por el Auditor",
            detail: "Sin bloqueantes.",
            stage_id: "review",
            attempt: 2,
            recorded_at: "2026-12-26T10:04:00Z",
          },
        },
      };
      renderThread(detail);

      const delivery = within(
        await screen.findByRole("region", { name: "Resumen de entrega" }),
      );
      expect(delivery.getByText(`6/6 comprobaciones superadas ${config.suffix}`)).toBeVisible();
      expect(delivery.queryByText("Candidato aprobado por el Auditor")).toBeNull();
      expect(delivery.queryByText("Aprobado por el Auditor")).toBeNull();
      const checksGlyph = delivery
        .getByText(`6/6 comprobaciones superadas ${config.suffix}`)
        .closest("div")
        ?.querySelector("svg[data-tone]");
      expect(checksGlyph).toHaveAttribute("data-tone", "idle");
    },
  );

  it.each([
    ["non-zero exit code", { exit_code: 1, error: null }],
    ["technical error text", { exit_code: 0, error: "SDK crashed before review" }],
  ] as const)(
    "never shows auditor approval when the review step has %s",
    async (_label, stepOverride) => {
      const detail = makeDeliveryDetail(makeTask({ status: "COMPLETED" }), [
        makeStep({ id: 1, stage_id: "verify", role: null, runner: "docker_checker", exit_code: 0, status: "success" }),
        makeStep({
          id: 2,
          stage_id: "review",
          role: "reviewer",
          runner: "opencode",
          status: "success",
          summary: "VERDICT: APPROVED",
          ...stepOverride,
        }),
      ]);
      renderThread(detail);
      const delivery = within(
        await screen.findByRole("region", { name: "Resumen de entrega" }),
      );
      expect(delivery.queryByText("Aprobado por el Auditor")).toBeNull();
      expect(delivery.queryByText("Dictamen de auditoría")).toBeNull();
    },
  );

  it("never shows auditor approval for ambiguous prose mixing approved and request-changes verdicts", async () => {
    const detail = makeDeliveryDetail(makeTask({ status: "COMPLETED" }), [
      makeStep({ id: 1, stage_id: "verify", role: null, runner: "docker_checker", exit_code: 0, status: "success" }),
      makeStep({
        id: 2,
        stage_id: "review",
        role: "reviewer",
        runner: "opencode",
        status: "success",
        summary: "Resumen de revisión.\nVERDICT: APPROVED\nVERDICT: REQUEST_CHANGES",
      }),
    ]);
    renderThread(detail);
    const delivery = within(
      await screen.findByRole("region", { name: "Resumen de entrega" }),
    );
    expect(delivery.queryByText("Aprobado por el Auditor")).toBeNull();
    expect(delivery.queryByText("Cambios solicitados por el Auditor")).toBeNull();
    expect(delivery.queryByText("Dictamen de auditoría")).toBeNull();
  });

  it.each([
    ["rdd_gate runner", { runner: "rdd_gate", status: "success" }],
    ["skipped step", { runner: "opencode", status: "skipped (not needed)" }],
  ] as const)(
    "never shows auditor approval for %s",
    async (_label, stepOverride) => {
      const detail = makeDeliveryDetail(makeTask({ status: "COMPLETED" }), [
        makeStep({ id: 1, stage_id: "verify", role: null, runner: "docker_checker", exit_code: 0, status: "success" }),
        makeStep({
          id: 2,
          stage_id: "review",
          role: "reviewer",
          summary: "VERDICT: APPROVED",
          ...stepOverride,
        }),
      ]);
      renderThread(detail);
      const delivery = within(
        await screen.findByRole("region", { name: "Resumen de entrega" }),
      );
      expect(delivery.queryByText("Aprobado por el Auditor")).toBeNull();
      expect(delivery.queryByText("Dictamen de auditoría")).toBeNull();
    },
  );

  it("never shows auditor approval from a review superseded by a later build or verify boundary", async () => {
    const detail = makeDeliveryDetail(makeTask({ status: "COMPLETED" }), [
      makeStep({ id: 1, stage_id: "verify", role: null, runner: "docker_checker", exit_code: 0, status: "success" }),
      makeStep({
        id: 2,
        stage_id: "review",
        role: "reviewer",
        runner: "opencode",
        status: "success",
        summary: "VERDICT: APPROVED",
      }),
      makeStep({
        id: 3,
        stage_id: "build",
        role: "builder",
        runner: "opencode",
        exit_code: 0,
        status: "success",
        summary: "Reimplementación posterior.",
      }),
    ]);
    renderThread(detail);
    const delivery = within(
      await screen.findByRole("region", { name: "Resumen de entrega" }),
    );
    expect(delivery.queryByText("Aprobado por el Auditor")).toBeNull();
    expect(delivery.queryByText("Dictamen de auditoría")).toBeNull();
  });

  it("shows the auditor approval for a valid review after the last verify boundary", async () => {
    const detail = makeDeliveryDetail(makeTask({ status: "COMPLETED" }), [
      makeStep({ id: 1, stage_id: "verify", role: null, runner: "docker_checker", exit_code: 0, status: "success" }),
      makeStep({
        id: 2,
        stage_id: "review",
        role: "reviewer",
        runner: "opencode",
        model: "sonnet",
        status: "success",
        exit_code: 0,
        error: null,
        summary: "Revisión independiente completada.\n\nVERDICT: APPROVED",
      }),
    ]);
    renderThread(detail);
    const delivery = within(
      await screen.findByRole("region", { name: "Resumen de entrega" }),
    );
    const label = delivery.getByText("Aprobado por el Auditor");
    expect(label).toBeVisible();
    expect(
      label.closest("div")?.parentElement?.querySelector("svg[data-tone]"),
    ).toHaveAttribute("data-tone", "pass");
  });

  it("resets open disclosures back to collapsed when switching tasks", async () => {
    const taskA = makeTask({
      task_id: "task-thread-a",
      title: "Tarea A",
      current_stage: "stage-a",
      context_brief: Array.from({ length: 9 }, (_, index) => `Linea A ${index + 1}`).join("\n"),
    });
    const taskB = makeTask({
      task_id: "task-thread-b",
      title: "Tarea B",
      current_stage: "stage-b",
      context_brief: Array.from({ length: 9 }, (_, index) => `Linea B ${index + 1}`).join("\n"),
    });
    const { router } = renderThread(makeDetail(taskA, []), [makeDetail(taskB, [])]);
    const user = userEvent.setup();
    const toggle = await screen.findByRole("button", { name: "Ver contexto del encargo" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByText(/Linea A 1/)).toBeVisible();

    await act(async () => {
      await router.navigate("/tasks/task-thread-b/thread");
    });
    await screen.findByText("stage-b");
    const nextToggle = await screen.findByRole("button", { name: "Ver contexto del encargo" });
    expect(nextToggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText(/Linea B 1/)).toBeNull();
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
