import { expect, test } from "@playwright/test";
import taskApproval from "../fixtures/api/task-approval.json" with { type: "json" };
import taskCompleted from "../fixtures/api/task-completed.json" with { type: "json" };
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

const CREATED_TASK_ID = "task-created-099";

test.describe("Task Detail, NewTaskSheet & DualComposer", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`creates task via + Nueva, inspects thread, /ask, /feedback, cancel & subtabs in ${theme}`, async ({
      page,
    }) => {
      await page.addInitScript((t) => localStorage.setItem("kband.theme", t), theme);

      let taskCancelled = false;
      let askAttempts = 0;

      const controller = await mockApi(page, {
        "POST /api/tasks": (req) => {
          const body = req.bodyJson as {
            repo_alias: string;
            title: string;
            workflow_name?: string;
            model_preset?: string | null;
            pause_after_spec?: boolean;
          };
          return {
            status: 201,
            body: {
              task: {
                task_id: CREATED_TASK_ID,
                repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
                title: body.title,
                status: "AWAITING_APPROVAL",
                current_stage: "spec",
                paused_from_stage: null,
                retry_after: null,
                worktree_path: null,
                branch_name: null,
                error: null,
                total_input_tokens: 120,
                total_output_tokens: 80,
                total_cached_tokens: 0,
                total_cost_usd: 0.004,
                created_at: "2026-12-11T08:50:00Z",
                updated_at: "2026-12-11T08:51:00Z",
                pr_url: null,
                context_brief: "Contexto inicial",
                pause_after_spec: Boolean(body.pause_after_spec),
                pending_decision_json: null,
                depends_on_task_id: null,
                workflow_name: body.workflow_name ?? "sdd",
                model_preset: body.model_preset ?? null,
                role_overrides_json: null,
                verification_evidence_json: null,
                source_issue_number: null,
                source_issue_url: null,
                verification_evidence: null,
                pending_decision: null,
              },
              step_runs: [
                {
                  id: 10,
                  task_id: CREATED_TASK_ID,
                  stage_id: "spec",
                  role: "spec_writer",
                  runner: "agy",
                  model: "fast",
                  attempt: 1,
                  exit_code: 0,
                  status: "success",
                  duration_sec: 3.4,
                  input_tokens: 120,
                  output_tokens: 80,
                  cached_tokens: 0,
                  cost_usd: 0.004,
                  summary: "Spec generada.",
                  error: null,
                  created_at: "2026-12-11T08:51:00Z",
                },
              ],
              verification_evidence: null,
              pending_decision: null,
              artifacts: [],
            },
          };
        },
        [`GET /api/tasks/${CREATED_TASK_ID}`]: () => ({
          status: 200,
          body: {
            task: {
              task_id: CREATED_TASK_ID,
              repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
              title: "Implementar visor multimedia",
              status: taskCancelled ? "CANCELLED" : "AWAITING_APPROVAL",
              current_stage: "spec",
              paused_from_stage: null,
              retry_after: null,
              worktree_path: null,
              branch_name: null,
              error: null,
              total_input_tokens: 120,
              total_output_tokens: 80,
              total_cached_tokens: 0,
              total_cost_usd: 0.004,
              created_at: "2026-12-11T08:50:00Z",
              updated_at: "2026-12-11T08:51:00Z",
              pr_url: null,
              context_brief: "Contexto inicial",
              pause_after_spec: true,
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
            },
            step_runs: [
              {
                id: 10,
                task_id: CREATED_TASK_ID,
                stage_id: "spec",
                role: "spec_writer",
                runner: "agy",
                model: "fast",
                attempt: 1,
                exit_code: 0,
                status: "success",
                duration_sec: 3.4,
                input_tokens: 120,
                output_tokens: 80,
                cached_tokens: 0,
                cost_usd: 0.004,
                summary: "Spec generada.",
                error: null,
                created_at: "2026-12-11T08:51:00Z",
              },
            ],
            verification_evidence: null,
            pending_decision: null,
            artifacts: [],
          },
        }),
        [`POST /api/tasks/${CREATED_TASK_ID}/ask`]: () => {
          askAttempts += 1;
          if (askAttempts === 1) {
            return { status: 409, body: { detail: "Task running" } };
          }
          return {
            status: 200,
            body: {
              task_id: CREATED_TASK_ID,
              answer: "La spec cubre **CA-7** y **Range 206**.",
              input_tokens: 40,
              output_tokens: 25,
              cached_tokens: 0,
              cost_usd: 0.002,
              runner: "agy",
              model: "fast",
            },
          };
        },
        [`POST /api/tasks/${CREATED_TASK_ID}/feedback`]: () => ({
          status: 200,
          body: {
            task: {
              task_id: CREATED_TASK_ID,
              repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
              title: "Implementar visor multimedia",
              status: "QUEUED",
              current_stage: "spec",
              paused_from_stage: null,
              retry_after: null,
              worktree_path: null,
              branch_name: null,
              error: null,
              total_input_tokens: 120,
              total_output_tokens: 80,
              total_cached_tokens: 0,
              total_cost_usd: 0.004,
              created_at: "2026-12-11T08:50:00Z",
              updated_at: "2026-12-11T08:52:00Z",
              pr_url: null,
              context_brief: "Contexto inicial",
              pause_after_spec: true,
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
            },
            step_runs: [],
            verification_evidence: null,
            pending_decision: null,
            artifacts: [],
          },
        }),
        [`POST /api/tasks/${CREATED_TASK_ID}/cancel`]: () => {
          taskCancelled = true;
          return {
            status: 200,
            body: {
              task: {
                task_id: CREATED_TASK_ID,
                repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
                title: "Implementar visor multimedia",
                status: "CANCELLED",
                current_stage: "spec",
                paused_from_stage: null,
                retry_after: null,
                worktree_path: null,
                branch_name: null,
                error: null,
                total_input_tokens: 120,
                total_output_tokens: 80,
                total_cached_tokens: 0,
                total_cost_usd: 0.004,
                created_at: "2026-12-11T08:50:00Z",
                updated_at: "2026-12-11T08:53:00Z",
                pr_url: null,
                context_brief: "Contexto inicial",
                pause_after_spec: true,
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
              },
              step_runs: [],
              verification_evidence: null,
              pending_decision: null,
              artifacts: [],
            },
          };
        },
      });

      const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [409] });
      await page.goto("/");

      // Open "+ Nueva" sheet and create a task
      await page.getByRole("button", { name: "Nueva" }).click();
      await page.getByLabel("Título").fill("Implementar visor multimedia");
      await page.getByLabel("Contexto").fill("Contexto inicial");
      await page.getByLabel("Workflow").selectOption("odd");
      await page.getByRole("switch", { name: /Refutación adversarial/ }).click();
      await page.getByLabel("Runner (refuter)").selectOption("codex");
      await page.getByLabel("Runner (worker)").selectOption("opencode");
      await expect(page.getByLabel(/^Runner \(/)).toHaveCount(5);
      await page.getByLabel("Workflow").selectOption("sdd");
      await expect(page.getByLabel(/^Runner \(/)).toHaveCount(3);
      await expect(page.getByRole("switch", { name: /Refutación adversarial/ })).toHaveCount(0);
      await page.getByRole("switch", { name: /Pausar tras la spec/ }).click();
      await page.getByRole("button", { name: "Crear tarea" }).click();

      await expect(page).toHaveURL(new RegExp(`/tasks/${CREATED_TASK_ID}/thread$`));

      const created = controller.requests.find(
        (request) => request.method === "POST" && request.pathname === "/api/tasks",
      )?.bodyJson;
      expect(created).toMatchObject({ workflow_name: "sdd", role_overrides: null });
      expect(created).not.toHaveProperty("enable_refuter", true);

      // Main shell TabBar/Rail is hidden on task detail
      await expect(page.getByRole("navigation", { name: "Espacios" })).toHaveCount(0);
      await expect(
        page.getByRole("heading", { level: 1, name: "Implementar visor multimedia" }),
      ).toBeVisible();
      await expect(page.getByText("Spec generada.")).toBeVisible();

      // 409 on /ask preserves draft and shows conflict message
      const composerBox = page.getByLabel("Pregunta sobre la tarea");
      await composerBox.fill("¿Cubre Range 206?");
      await page.getByRole("button", { name: "Enviar" }).click();
      await expect(page.getByRole("alert").filter({ hasText: "La tarea está en ejecución" })).toBeVisible();
      await expect(composerBox).toHaveValue("¿Cubre Range 206?");

      // Retry /ask succeeds and appends to thread
      await page.getByRole("button", { name: "Enviar" }).click();
      await expect(page.getByText(/La spec cubre/)).toBeVisible();
      await expect(composerBox).toHaveValue("");

      await expectHealthyView(page, `task-detail-thread-${theme}`, guard);

      // Subtabs update URL and preserve /ask history when returning to Hilo
      await page.getByRole("tab", { name: "Diff" }).click();
      await expect(page).toHaveURL(new RegExp(`/tasks/${CREATED_TASK_ID}/diff$`));
      await page.getByRole("tab", { name: "Evidencias" }).click();
      await expect(page).toHaveURL(new RegExp(`/tasks/${CREATED_TASK_ID}/evidence$`));
      await page.getByRole("tab", { name: "Hilo" }).click();
      await expect(page).toHaveURL(new RegExp(`/tasks/${CREATED_TASK_ID}/thread$`));
      await expect(page.getByText(/La spec cubre/)).toBeVisible();

      // Switch to Pedir cambios -> POST /feedback
      await page.getByRole("radio", { name: "Pedir cambios" }).click();
      await page.getByLabel("Etapa destino").selectOption("build");
      await page.getByLabel("Instrucciones de cambio").fill("Añade test de Range 206");
      await page.getByRole("button", { name: "Enviar" }).click();
      await expect.poll(() =>
        controller.requests.find((r) => r.pathname === `/api/tasks/${CREATED_TASK_ID}/feedback`)?.bodyJson,
      ).toEqual({ message: "Añade test de Range 206", target_stage: "build" });

      // Cancelar confirmation sheet -> POST /cancel
      await page.getByRole("button", { name: "Cancelar" }).click();
      await page.getByLabel("Motivo (opcional)").fill("Duplicada");
      await page.getByRole("button", { name: "Confirmar cancelación" }).click();
      await expect.poll(() =>
        controller.requests.find((r) => r.pathname === `/api/tasks/${CREATED_TASK_ID}/cancel`)?.bodyJson,
      ).toEqual({ reason: "Duplicada" });

      // Atrás returns to Atención
      await page.getByRole("link", { name: "Volver a Atención" }).click();
      await expect(page).toHaveURL(/\/$/);
    });
  }

  test("shows the review disagreement and links to the acceptance receipt", async ({ page }) => {
    const taskId = taskCompleted.task.task_id;
    const criterion = "La configuración se lee desde el destino acordado.";
    const review = "La auditoría solicita una segunda revisión del destino.";
    const acceptance = {
      mode: "enforce",
      status: "pass",
      fingerprint: "a1".repeat(32),
      candidate: "ba".repeat(32),
      results: [
        {
          id: "leer-configuracion",
          criterion,
          status: "pass",
          duration_sec: 1.25,
          reason: "Observed stdout matched the expected output.",
        },
      ],
    };
    const check = taskCompleted.step_runs[1];
    await mockApi(page, {
      [`GET /api/tasks/${taskId}`]: {
        body: {
          ...taskCompleted,
          task: {
            ...taskCompleted.task,
            status: "AWAITING_APPROVAL",
            current_stage: "audit",
            error: `Acceptance passed. Independent review needs a human decision.\n${review}`,
          },
          step_runs: [
            ...taskCompleted.step_runs,
            {
              ...check,
              id: 20,
              stage_id: "acceptance_policy",
              runner: "acceptance_policy",
              summary: "Política interna de aceptación",
            },
            {
              ...check,
              id: 21,
              stage_id: "acceptance",
              runner: "acceptance",
              status: "pass",
              duration_sec: 1.25,
              summary: JSON.stringify({ phase: "verify", ...acceptance }),
            },
          ],
          verification_evidence: { ...taskCompleted.verification_evidence, artifacts: [], acceptance },
        },
      },
    });

    const guard = attachConsoleGuard(page);
    await page.goto(`/tasks/${taskId}/thread`);
    const attention = page.getByRole("region", { name: "Requiere tu atención" });
    await expect(attention.getByText("Discrepancia entre aceptación y auditoría")).toBeVisible();
    await expect(attention.getByText(review)).toBeVisible();
    await expect(attention.getByRole("button", { name: "Aprobar" })).toBeVisible();
    await expect(page.getByRole("alert")).toHaveCount(0);

    const history = page.getByRole("list", { name: "Historial de etapas" });
    await expect(history.getByText("Fallback SPA implementado con tests.")).toBeVisible();
    await expect(history.getByText("acceptance_policy")).toHaveCount(0);
    await expect(history.getByText("Política interna de aceptación")).toHaveCount(0);
    await expect(history.getByText(criterion)).toHaveCount(0);
    const row = history.getByRole("listitem").filter({ has: page.getByText("Aceptación", { exact: true }) });
    await expect(row.getByText("Cumple", { exact: true })).toBeVisible();
    await expect(row.locator('[data-tone="pass"]')).toBeVisible();
    await expectHealthyView(page, "task-detail-acceptance-disagreement", guard);

    await row.getByRole("link", { name: "Último recibo en Evidencias" }).click();
    await expect(page).toHaveURL(new RegExp(`/tasks/${taskId}/evidence$`));
    const receipt = page.getByRole("region", { name: "Aceptación funcional" });
    await expect(receipt.getByText("Modo obligatorio")).toBeVisible();
    await expect(receipt.getByText(criterion)).toBeVisible();
    await expect(receipt.getByText("La salida observada coincide con la esperada.")).toBeVisible();
    await expectHealthyView(page, "task-detail-acceptance-receipt", guard);
  });

  test("renders ADR AttentionBlock, disables composer on RUNNING, and handles Error -> Retry", async ({
    page,
  }) => {
    let failDetail = true;
    await mockApi(page, {
      "GET /api/tasks/task-adr-001": () => {
        if (failDetail) {
          return { status: 500, delayMs: 120, body: { detail: "Task lookup failed" } };
        }
        return {
          status: 200,
          body: {
            task: {
              task_id: "task-adr-001",
              repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
              title: "Elegir almacenamiento de sesiones",
              status: "AWAITING_APPROVAL",
              current_stage: "spec",
              paused_from_stage: null,
              retry_after: null,
              worktree_path: null,
              branch_name: null,
              error: null,
              total_input_tokens: 400,
              total_output_tokens: 220,
              total_cached_tokens: 80,
              total_cost_usd: 0.012,
              created_at: "2026-12-11T08:48:35Z",
              updated_at: "2026-12-11T08:48:35Z",
              pr_url: null,
              context_brief: null,
              pause_after_spec: false,
              pending_decision_json: null,
              depends_on_task_id: null,
              workflow_name: "sdd",
              model_preset: "balanced",
              role_overrides_json: null,
              verification_evidence_json: null,
              source_issue_number: null,
              source_issue_url: null,
              verification_evidence: null,
              pending_decision: {
                summary: "¿Dónde persistir las sesiones activas?",
                affected_adrs: ["ADR-0002"],
                options: ["SQLite local", "Redis compartido"],
                raw_block: "SPEC_DECISION",
              },
            },
            step_runs: [],
            verification_evidence: null,
            pending_decision: {
              summary: "¿Dónde persistir las sesiones activas?",
              affected_adrs: ["ADR-0002"],
              options: ["SQLite local", "Redis compartido"],
              raw_block: "SPEC_DECISION",
            },
            artifacts: [],
          },
        };
      },
    });

    const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [500] });
    await page.goto("/tasks/task-adr-001/thread");

    await expect(page.getByRole("status", { name: /Cargando/ })).toBeVisible();
    await expect(page.getByRole("alert").filter({ hasText: "Task lookup failed" })).toBeVisible();

    failDetail = false;
    await page.getByRole("button", { name: "Reintentar" }).click();
    await expect(
      page.getByRole("group", { name: "¿Dónde persistir las sesiones activas?" }),
    ).toBeVisible();
    await expectHealthyView(page, "task-detail-adr", guard);

    // RUNNING task hides interactive composer and shows notice
    await page.goto("/tasks/task-running-003/thread");
    await expect(page.getByText("El compositor se activa cuando la tarea se detenga")).toBeVisible();
    await expect(page.getByRole("textbox")).toHaveCount(0);
    await expectHealthyView(page, "task-detail-running", guard);
  });

  test("renders 'Aprobar y mergear' and 'Solo aprobar' on risk_gate PR task and sends merge:false", async ({
    page,
  }) => {
    let approvedOnly = false;
    const controller = await mockApi(page, {
      "GET /api/tasks/task-approval-002": () => ({
        status: 200,
        body: {
          ...taskApproval,
          task: {
            ...taskApproval.task,
            status: approvedOnly ? "COMPLETED" : "AWAITING_APPROVAL",
            current_stage: "risk_gate",
            pr_url: "https://github.com/org/repo/pull/42",
          },
        },
      }),
      "POST /api/tasks/task-approval-002/approve": () => {
        approvedOnly = true;
        return {
          status: 200,
          body: {
            ...taskApproval,
            task: {
              ...taskApproval.task,
              status: "COMPLETED",
              current_stage: "risk_gate",
              pr_url: "https://github.com/org/repo/pull/42",
            },
          },
        };
      },
    });

    const guard = attachConsoleGuard(page);
    await page.goto("/tasks/task-approval-002/thread");
    const attention = page.getByRole("region", { name: "Requiere tu atención" });
    await expect(attention.getByRole("button", { name: "Aprobar y mergear" })).toBeVisible();
    await expect(attention.getByRole("button", { name: "Solo aprobar" })).toBeVisible();
    await expect(attention.locator(".bg-accent-primary")).toHaveCount(1);
    await expectHealthyView(page, "task-detail-risk-gate-pr", guard);

    await attention.getByRole("button", { name: "Solo aprobar" }).click();
    await expect
      .poll(() =>
        controller.requests.find((r) => r.pathname === "/api/tasks/task-approval-002/approve")
          ?.bodyJson,
      )
      .toEqual({ merge: false });
  });
});
