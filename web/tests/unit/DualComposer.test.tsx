import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { createAppQueryClient } from "@/api/queryClient";
import type { MetaResponse, TaskRecord } from "@/api/types";
import { DualComposer } from "@/features/task/DualComposer";
import { server } from "./msw/server";

const META_FIXTURE: MetaResponse = {
  repos: [{ alias: "alpha", path: "/tmp/repo-alpha" }],
  workflows: [
    {
      name: "sdd",
      description: "SDD",
      source: "builtin",
      stages: [
        {
          id: "spec",
          kind: "agent",
          enabled: true,
          role: "spec_writer",
          skills: [],
          commands: [],
          read_only: false,
          on_failure_goto: null,
          on_escalate_goto: null,
          max_retries: 2,
          require_approval: false,
          prompt_instructions: null,
          decision_gate: true,
          inject_context_brief: true,
          audit_verdict: null,
          risk_tiered_review: false,
          handoff_output: false,
        },
        {
          id: "build",
          kind: "agent",
          enabled: true,
          role: "builder",
          skills: [],
          commands: [],
          read_only: false,
          on_failure_goto: null,
          on_escalate_goto: null,
          max_retries: 3,
          require_approval: false,
          prompt_instructions: null,
          decision_gate: false,
          inject_context_brief: true,
          audit_verdict: null,
          risk_tiered_review: false,
          handoff_output: false,
        },
        {
          id: "disabled_stage",
          kind: "agent",
          enabled: false,
          role: null,
          skills: [],
          commands: [],
          read_only: false,
          on_failure_goto: null,
          on_escalate_goto: null,
          max_retries: 1,
          require_approval: false,
          prompt_instructions: null,
          decision_gate: false,
          inject_context_brief: false,
          audit_verdict: null,
          risk_tiered_review: false,
          handoff_output: false,
        },
      ],
    },
  ],
  default_workflow: "sdd",
  presets: {},
  model_catalog: {},
  registered_runners: ["agy"],
  effective_settings: { active_preset: null, roles: {} },
};

function makeTask(overrides: Partial<TaskRecord> = {}): TaskRecord {
  return {
    task_id: "task-test-001",
    repo_path: "/tmp/repo-alpha",
    title: "Test task",
    status: "COMPLETED",
    current_stage: "build",
    paused_from_stage: null,
    retry_after: null,
    worktree_path: null,
    branch_name: null,
    error: null,
    total_input_tokens: 100,
    total_output_tokens: 50,
    total_cached_tokens: 0,
    total_cost_usd: 0.01,
    created_at: "2026-12-11T08:00:00Z",
    updated_at: "2026-12-11T08:05:00Z",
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
    verification_evidence: null,
    pending_decision: null,
    ...overrides,
  };
}

function renderComposer(task: TaskRecord, initialEntry = "/tasks/task-test-001/thread") {
  const queryClient = createAppQueryClient({ onUnauthorized: () => {} });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <DualComposer task={task} meta={META_FIXTURE} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("DualComposer", () => {
  it("renders disabled info row when task is RUNNING or QUEUED", () => {
    const { rerender } = renderComposer(makeTask({ status: "RUNNING" }));
    expect(screen.getByText("El compositor se activa cuando la tarea se detenga")).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();

    const queryClient = createAppQueryClient({ onUnauthorized: () => {} });
    rerender(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/tasks/task-test-001/thread"]}>
          <DualComposer task={makeTask({ status: "QUEUED" })} meta={META_FIXTURE} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(screen.getByText("El compositor se activa cuando la tarea se detenga")).toBeInTheDocument();
  });

  it("initializes in feedback mode when ?compose=feedback is present", () => {
    renderComposer(makeTask({ status: "AWAITING_APPROVAL" }), "/tasks/task-test-001/thread?compose=feedback");
    const feedbackRadio = screen.getByRole("radio", { name: "Pedir cambios" });
    expect(feedbackRadio).toHaveAttribute("aria-checked", "true");
    expect(screen.getByLabelText("Etapa destino")).toBeInTheDocument();
  });

  it("submits /ask on Enter, inserts newline on Shift+Enter, and clears draft on success", async () => {
    const askBodies: unknown[] = [];
    server.use(
      http.post("/api/tasks/task-test-001/ask", async ({ request }) => {
        askBodies.push(await request.json());
        return HttpResponse.json({
          task_id: "task-test-001",
          answer: "Respuesta de prueba",
          input_tokens: 10,
          output_tokens: 20,
          cached_tokens: 0,
          cost_usd: 0.001,
          runner: "agy",
          model: "fast",
        });
      }),
    );

    const user = userEvent.setup();
    renderComposer(makeTask());

    const input = screen.getByRole("textbox");
    await user.type(input, "Linea 1{Shift>}{Enter}{/Shift}Linea 2");
    expect(input).toHaveValue("Linea 1\nLinea 2");
    expect(askBodies).toHaveLength(0);

    await user.keyboard("{Enter}");

    await waitFor(() => {
      expect(askBodies).toEqual([{ question: "Linea 1\nLinea 2" }]);
    });
    await waitFor(() => {
      expect(input).toHaveValue("");
    });
  });

  it("preserves draft and shows conflict message on 409 from /ask", async () => {
    server.use(
      http.post("/api/tasks/task-test-001/ask", () =>
        HttpResponse.json({ detail: "Task is currently running" }, { status: 409 }),
      ),
    );

    const user = userEvent.setup();
    renderComposer(makeTask());

    const input = screen.getByRole("textbox");
    await user.type(input, "¿Por qué falló?");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("La tarea está en ejecución; vuelve a intentarlo cuando se detenga");
    expect(input).toHaveValue("¿Por qué falló?");
  });

  it("posts {message, target_stage} to /feedback in Pedir cambios mode", async () => {
    const feedbackBodies: unknown[] = [];
    server.use(
      http.post("/api/tasks/task-test-001/feedback", async ({ request }) => {
        feedbackBodies.push(await request.json());
        return HttpResponse.json({
          task: makeTask({ status: "QUEUED" }),
          step_runs: [],
          verification_evidence: null,
          pending_decision: null,
          artifacts: [],
        });
      }),
    );

    const user = userEvent.setup();
    renderComposer(makeTask());

    await user.click(screen.getByRole("radio", { name: "Pedir cambios" }));
    const select = screen.getByLabelText("Etapa destino");
    await user.selectOptions(select, "spec");

    const input = screen.getByRole("textbox");
    await user.type(input, "Añade criterio CA-15");
    await user.click(screen.getByRole("button", { name: "Enviar" }));

    await waitFor(() => {
      expect(feedbackBodies).toEqual([{ message: "Añade criterio CA-15", target_stage: "spec" }]);
    });
    await waitFor(() => {
      expect(input).toHaveValue("");
    });
  });
});
