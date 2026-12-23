import { createHash } from "node:crypto";
import { expect, test } from "@playwright/test";
import { attachConsoleGuard, captureMobileEvidence, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

const SYNTHETIC_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);
const SYNTHETIC_PNG_SHA = createHash("sha256").update(SYNTHETIC_PNG).digest("hex");

test.describe("Atención space", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`renders populated sections, ADR/approval actions, live SSE & console in ${theme}`, async ({
      page,
    }) => {
      await page.addInitScript((t) => localStorage.setItem("kband.theme", t), theme);

      let adrDecided = false;
      let approved = false;

      const controller = await mockApi(page, {
        "GET /api/tasks": (req) => {
          const sp = new URLSearchParams(req.search);
          const statusFilter = sp.get("status")?.toUpperCase();
          const repoFilter = sp.get("repo");
          // Start from fixture tasks and apply interactive mutations in memory.
          return {
            status: 200,
            body: (() => {
              // Let default fixture logic be reproduced cleanly with live state
              const base = [
                {
                  task_id: "task-227d852b8a",
                  repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-beta",
                  title: "Implement auth audit endpoint",
                  status: "QUEUED",
                  current_stage: "spec",
                  paused_from_stage: null,
                  retry_after: null,
                  worktree_path: null,
                  branch_name: null,
                  error: null,
                  total_input_tokens: 0,
                  total_output_tokens: 0,
                  total_cached_tokens: 0,
                  total_cost_usd: 0,
                  created_at: "2026-12-11T08:39:49.943218+00:00",
                  updated_at: "2026-12-11T08:39:49.943218+00:00",
                  pr_url: null,
                  context_brief: null,
                  pause_after_spec: false,
                  pending_decision_json: null,
                  depends_on_task_id: null,
                  workflow_name: "sdd",
                  model_preset: "fast",
                  role_overrides_json: null,
                  verification_evidence_json: null,
                  source_issue_number: null,
                  source_issue_url: null,
                  verification_evidence: null,
                  pending_decision: null,
                },
                {
                  task_id: "task-failed-005",
                  repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-beta",
                  title: "Migrar esquema legado",
                  status: "FAILED",
                  current_stage: "check",
                  paused_from_stage: null,
                  retry_after: null,
                  worktree_path: null,
                  branch_name: null,
                  error: "Command 'pytest' failed with exit code 1.",
                  total_input_tokens: 0,
                  total_output_tokens: 0,
                  total_cached_tokens: 0,
                  total_cost_usd: 0,
                  created_at: "2026-12-11T08:39:49.809419+00:00",
                  updated_at: "2026-12-11T08:39:49.810019+00:00",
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
                },
                {
                  task_id: "task-completed-004",
                  repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
                  title: "Corregir fallback SPA 404/405",
                  status: "COMPLETED",
                  current_stage: "risk_gate",
                  paused_from_stage: null,
                  retry_after: null,
                  worktree_path: null,
                  branch_name: null,
                  error: null,
                  total_input_tokens: 1200,
                  total_output_tokens: 600,
                  total_cached_tokens: 300,
                  total_cost_usd: 0.045,
                  created_at: "2026-12-11T08:39:49.806000+00:00",
                  updated_at: "2026-12-11T08:39:49.808446+00:00",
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
                },
                {
                  task_id: "task-running-003",
                  repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
                  title: "Refactorizar adaptador de logs en vivo",
                  status: "RUNNING",
                  current_stage: "build",
                  paused_from_stage: null,
                  retry_after: null,
                  worktree_path: null,
                  branch_name: null,
                  error: null,
                  total_input_tokens: 320,
                  total_output_tokens: 180,
                  total_cached_tokens: 0,
                  total_cost_usd: 0.009,
                  created_at: new Date(Date.now() - 125_000).toISOString(),
                  updated_at: new Date().toISOString(),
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
                },
                {
                  task_id: "task-approval-002",
                  repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-beta",
                  title: "Añadir exportacion CSV en métricas",
                  status: approved ? "COMPLETED" : "AWAITING_APPROVAL",
                  current_stage: "risk_gate",
                  paused_from_stage: null,
                  retry_after: null,
                  worktree_path: null,
                  branch_name: null,
                  error: null,
                  total_input_tokens: 900,
                  total_output_tokens: 450,
                  total_cached_tokens: 150,
                  total_cost_usd: 0.031,
                  created_at: "2026-12-11T08:39:49.803557+00:00",
                  updated_at: "2026-12-11T08:39:49.804354+00:00",
                  pr_url: null,
                  context_brief: null,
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
                {
                  task_id: "task-adr-001",
                  repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
                  title: "Elegir almacenamiento de sesiones",
                  status: adrDecided ? "QUEUED" : "AWAITING_APPROVAL",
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
                  created_at: "2026-12-11T08:39:49.801630+00:00",
                  updated_at: "2026-12-11T08:39:49.803003+00:00",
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
                  pending_decision: adrDecided
                    ? null
                    : {
                        summary: "¿Dónde persistir las sesiones activas?",
                        affected_adrs: ["ADR-0002", "ADR-0003"],
                        options: [
                          "SQLite local (sin dependencias externas, latencia < 2ms)",
                          "Redis compartido (multi-instancia, requiere servicio extra)",
                          "Memoria del proceso (se pierde al reiniciar)",
                        ],
                        raw_block: "SPEC_DECISION: NEEDS_HUMAN_DECISION",
                      },
                },
              ];
              let filtered = base;
              if (statusFilter) {
                filtered = filtered.filter((t) => t.status === statusFilter);
              }
              if (repoFilter) {
                filtered = filtered.filter((t) => t.repo_path.endsWith(`repo-${repoFilter}`));
              }
              return { tasks: filtered };
            })(),
          };
        },
        "POST /api/tasks/task-adr-001/decide": () => {
          adrDecided = true;
          return { status: 200, body: { task: { task_id: "task-adr-001", status: "QUEUED" } } };
        },
        "POST /api/tasks/task-approval-002/approve": () => {
          approved = true;
          return { status: 200, body: { task: { task_id: "task-approval-002", status: "COMPLETED" } } };
        },
        "GET /api/events": {
          status: 200,
          delayMs: 250,
          headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
          body: [
            "retry: 60000",
            "id: 1",
            "event: stage_completed",
            `data: ${JSON.stringify({
              event_type: "stage_completed",
              task_id: "task-running-003",
              repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
              title: "Refactorizar adaptador de logs en vivo",
              status: "RUNNING",
              stage_id: "build",
              total_cost_usd: 0.011,
              message: "build completed",
              created_at: new Date().toISOString(),
            })}`,
            "",
            "",
          ].join("\n"),
        },
        "GET /api/tasks/task-running-003/stream": {
          status: 200,
          headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
          body: [
            "retry: 60000",
            "id: evt:1|log:2",
            "event: live_log",
            `data: ${JSON.stringify({
              seq: 1,
              ts: new Date().toISOString(),
              task_id: "task-running-003",
              stage_id: "build",
              stream: "stdout",
              text: "$ pytest tests/test_web_spa_fallback.py",
            })}`,
            "",
            "id: evt:1|log:3",
            "event: live_log",
            `data: ${JSON.stringify({
              seq: 2,
              ts: new Date().toISOString(),
              task_id: "task-running-003",
              stage_id: "build",
              stream: "stdout",
              text: "4 passed in 0.44s",
            })}`,
            "",
            "",
          ].join("\n"),
        },
      });

      const guard = attachConsoleGuard(page);
      await page.goto("/");

      await expect(page.getByRole("heading", { level: 1, name: "Atención" })).toBeVisible();
      await expect(page.getByRole("heading", { level: 2, name: /Requiere tu atención/ })).toBeVisible();
      await expect(page.getByRole("heading", { level: 2, name: /En curso/ })).toBeVisible();
      await expect(page.getByRole("heading", { level: 2, name: /Recientes/ })).toBeVisible();

      // Badge on Atención nav link shows 2 pending items
      const nav = page.getByRole("navigation", { name: "Espacios" });
      await expect(nav.getByRole("link", { name: /Atención.*2 pendientes/ })).toBeVisible();

      // Live run starts at 2/6 ("build") and advances to 3/6 ("check") after SSE stage_completed
      const liveSection = page.locator("section", {
        has: page.getByRole("heading", { level: 2, name: /En curso/ }),
      });
      await expect(liveSection.getByText("Refactorizar adaptador de logs en vivo")).toBeVisible();
      await expect(liveSection.getByText("3/6")).toBeVisible({ timeout: 5000 });

      // Stream for task logs is NOT opened until Consola is expanded
      expect(
        controller.requests.filter((r) => r.pathname === "/api/tasks/task-running-003/stream"),
      ).toHaveLength(0);
      await liveSection.getByRole("button", { name: /Consola/ }).click();
      await expect(liveSection.getByText("$ pytest tests/test_web_spa_fallback.py")).toBeVisible();
      await expect(liveSection.getByText("4 passed in 0.44s")).toBeVisible();

      // Anti-Carditis check: no box-shadows on canvas sections
      const shadows = await page.evaluate(() =>
        Array.from(document.querySelectorAll("main section *"))
          .filter((el) => getComputedStyle(el).boxShadow !== "none")
          .map((el) => el.className),
      );
      expect(shadows).toEqual([]);

      await expectHealthyView(page, `attention-populated-${theme}`, guard);

      // Decide ADR option 2 -> POST /api/tasks/task-adr-001/decide { option: 2 }
      const adrGroup = page.getByRole("group", { name: "¿Dónde persistir las sesiones activas?" });
      await adrGroup.getByText(/Redis compartido/).click();
      await page.getByRole("button", { name: "Decidir" }).click();
      await expect.poll(() =>
        controller.requests.find((r) => r.pathname === "/api/tasks/task-adr-001/decide")?.bodyJson,
      ).toEqual({ option: 2 });

      // Badge decrements to 1
      await expect(nav.getByRole("link", { name: /Atención.*1 pendientes/ })).toBeVisible();

      // Approve final risk_gate task-approval-002 with optional note -> POST .../approve { merge: true }
      await expect(page.getByRole("button", { name: "Solo aprobar" })).toBeVisible();
      await page.getByLabel("Nota (opcional)").fill("LGTM");
      await page.getByRole("button", { name: "Aprobar y mergear" }).click();
      await expect.poll(() =>
        controller.requests.find((r) => r.pathname === "/api/tasks/task-approval-002/approve")?.bodyJson,
      ).toEqual({ note: "LGTM", merge: true });

      await expect(page.getByText("Nada requiere tu atención")).toBeVisible();

      // Recientes filters
      const recentSection = page.locator("section", {
        has: page.getByRole("heading", { level: 2, name: /Recientes/ }),
      });
      await recentSection.getByRole("radio", { name: "Completadas" }).click();
      await expect(recentSection.getByText("Corregir fallback SPA 404/405")).toBeVisible();
      await expect(recentSection.getByText("Migrar esquema legado")).toHaveCount(0);

      await recentSection.getByRole("radio", { name: "Todas" }).click();
      await recentSection.getByLabel("Filtrar por repositorio").selectOption("alpha");
      await expect(recentSection.getByText("Refactorizar adaptador de logs en vivo")).toBeVisible();
      await expect(recentSection.getByText("Migrar esquema legado")).toHaveCount(0);
    });
  }

  test("handles Loading, Empty and Error states cleanly", async ({ page }) => {
    let failTasks = true;
    await mockApi(page, {
      "GET /api/tasks": () => {
        if (failTasks) {
          return { status: 500, delayMs: 200, body: { detail: "DB offline" } };
        }
        return { status: 200, body: { tasks: [] } };
      },
    });

    const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [500] });
    await page.goto("/");

    // Loading state shows skeleton rows
    await expect(page.getByRole("status", { name: /Cargando/ }).first()).toBeVisible();

    // Error state appears and recovers on retry
    await expect(page.getByRole("alert").filter({ hasText: "DB offline" }).first()).toBeVisible();
    failTasks = false;
    await page.getByRole("button", { name: "Reintentar" }).first().click();

    // Empty state across all 3 sections
    await expect(page.getByText("Nada requiere tu atención")).toBeVisible();
    await expect(page.getByText("Sin tareas en ejecución")).toBeVisible();
    await expect(page.getByText("No hay tareas que coincidan")).toBeVisible();
    await expectHealthyView(page, "attention-empty", guard);
  });

  test("renders risk_gate briefing, valid vs stale captures, accessible order & mobile capture", async ({
    page,
  }) => {
    const taskId = "task-risk-briefing-01";
    const taskBase = {
      task_id: taskId,
      repo_path: "/tmp/kband-fixtures-synthetic/repo-demo",
      title: "Tarjeta de decisión comprensible",
      status: "AWAITING_APPROVAL",
      current_stage: "risk_gate",
      paused_from_stage: null,
      retry_after: null,
      worktree_path: null,
      branch_name: "factory/task-risk-briefing-01",
      error: null,
      total_input_tokens: 420,
      total_output_tokens: 180,
      total_cached_tokens: 0,
      total_cost_usd: 0.012,
      created_at: "2026-12-16T10:00:00+00:00",
      updated_at: "2026-12-16T10:05:00+00:00",
      pr_url: "https://github.com/example/demo/pull/99",
      context_brief: null,
      pause_after_spec: false,
      pending_decision_json: null,
      depends_on_task_id: null,
      workflow_name: "compass-odd",
      model_preset: null,
      role_overrides_json: null,
      verification_evidence_json: null,
      source_issue_number: null,
      source_issue_url: null,
      verification_evidence: null,
      pending_decision: null,
    };

    let staleMode = false;

    await mockApi(page, {
      "GET /api/tasks": () => ({ status: 200, body: { tasks: [taskBase] } }),
      [`GET /api/tasks/${taskId}`]: () => ({
        status: 200,
        body: {
          task: taskBase,
          step_runs: [],
          pending_decision: null,
          artifacts: [],
          evidence_stale: staleMode,
          retry_diagnostics: null,
          verification_evidence: {
            stage_id: "verify",
            attempt: 1,
            candidate_digest: "cd".repeat(32),
            checks: [
              {
                command: "pytest -q",
                passed: true,
                exit_code: 0,
                duration_sec: 1.4,
                error_excerpt: null,
              },
              {
                command: "npm --prefix web run test",
                passed: true,
                exit_code: 0,
                duration_sec: 2.1,
                error_excerpt: null,
              },
            ],
            all_checks_passed: true,
            tampering: {
              flagged: true,
              deleted_test_files: [],
              modified_test_files: ["tests/test_existing.py"],
              added_skip_markers: [],
              modified_check_configs: [],
              reasons: ["destructive edit in pre-existing test file: tests/test_existing.py (-2 lines)"],
            },
            risk_level: "high_risk",
            triggered_risk_rules: [
              "max_diff_lines:460>400",
              "test_tampering:destructive edit in pre-existing test file: tests/test_existing.py (-2 lines)",
            ],
            exception_summary: null,
            artifacts: [
              {
                path: "aprobacion-movil.png",
                kind: "screenshot",
                mime_type: "image/png",
                size_bytes: SYNTHETIC_PNG.length,
                sha256: SYNTHETIC_PNG_SHA,
              },
            ],
            recorded_at: "2026-12-16T10:03:00+00:00",
            evidence_stale: staleMode,
          },
          approval_summary: {
            change_summary:
              "Añade resumen humano de cambio, reglas explicadas, veredicto del Auditor y capturas vigentes antes de aprobar.",
            change_summary_missing: false,
            risk_level: "high_risk",
            risk_label: "Riesgo alto · requiere revisión humana",
            risk_rules: [
              {
                code: "max_diff_lines:460>400",
                label: "Tamaño del diff",
                explanation: "El cambio modifica 460 líneas, por encima del límite de 400.",
              },
              {
                code: "test_tampering:destructive edit in pre-existing test file: tests/test_existing.py (-2 lines)",
                label: "Cambios en pruebas",
                explanation:
                  "Edita líneas en una prueba preexistente: tests/test_existing.py (-2 lines).",
              },
            ],
            checks: {
              total: 2,
              passed_count: 2,
              failed_count: 0,
              passed_commands: ["pytest -q", "npm --prefix web run test"],
              failed_commands: [],
              summary: "2/2 comprobaciones superadas",
            },
            tampering_flagged: true,
            tampering_audit: {
              status: "approved",
              label: "Candidato aprobado por el Auditor",
              detail:
                "El último paso del Auditor aprobó este candidato; el aviso permanece visible para tu revisión.",
              stage_id: "code_audit",
              attempt: 1,
              recorded_at: "2026-12-16T10:04:00+00:00",
            },
          },
        },
      }),
    });

    await page.route(`**/api/tasks/${taskId}/artifacts/*`, async (route) => {
      await route.fulfill({
        status: 200,
        headers: { "content-type": "image/png" },
        body: SYNTHETIC_PNG,
      });
    });

    const guard = attachConsoleGuard(page);
    await page.goto("/");

    const card = page.getByRole("article", {
      name: "Aprobación pendiente: Tarjeta de decisión comprensible",
    });
    await expect(card.getByText(/Añade resumen humano de cambio/)).toBeVisible();
    await expect(card.getByText("Riesgo alto · requiere revisión humana")).toBeVisible();
    await expect(card.getByText("2/2 comprobaciones superadas")).toBeVisible();
    await expect(card.getByText("Candidato aprobado por el Auditor")).toBeVisible();

    const thumbBtn = card.getByRole("button", { name: "Ampliar aprobacion-movil.png" });
    const changesLink = card.getByRole("link", { name: "Pedir cambios" });
    const soloBtn = card.getByRole("button", { name: "Solo aprobar" });
    const mergeBtn = card.getByRole("button", { name: "Aprobar y mergear" });

    await expect(thumbBtn).toBeVisible();
    await expect(changesLink).toBeVisible();
    await expect(soloBtn).toBeVisible();
    await expect(mergeBtn).toBeVisible();

    // Unique primary CTA
    await expect(card.locator(".bg-accent-primary")).toHaveCount(1);
    await expect(mergeBtn).toHaveClass(/bg-accent-primary/);

    // Verify accessible order via ariaSnapshot: summary and capture precede actions
    const cardSnap = await card.ariaSnapshot();
    const idxSummary = cardSnap.indexOf("Añade resumen humano de cambio");
    const idxRisk = cardSnap.indexOf("Riesgo alto · requiere revisión humana");
    const idxChecks = cardSnap.indexOf("2/2 comprobaciones superadas");
    const idxAudit = cardSnap.indexOf("Candidato aprobado por el Auditor");
    const idxThumb = cardSnap.indexOf('button "Ampliar aprobacion-movil.png"');
    const idxChanges = cardSnap.indexOf('link "Pedir cambios"');
    const idxSolo = cardSnap.indexOf('button "Solo aprobar"');
    const idxMerge = cardSnap.indexOf('button "Aprobar y mergear"');
    expect(idxSummary).toBeGreaterThan(-1);
    expect(idxRisk).toBeGreaterThan(idxSummary);
    expect(idxChecks).toBeGreaterThan(idxRisk);
    expect(idxAudit).toBeGreaterThan(idxChecks);
    expect(idxThumb).toBeGreaterThan(idxAudit);
    expect(idxChanges).toBeGreaterThan(idxThumb);
    expect(idxSolo).toBeGreaterThan(idxChanges);
    expect(idxMerge).toBeGreaterThan(idxSolo);

    await expectHealthyView(page, "attention-risk-gate-valid", guard);
    await captureMobileEvidence(page, "aprobacion-movil");

    // Clicking valid capture opens fullscreen viewer
    await thumbBtn.click();
    const viewer = page.getByRole("dialog");
    await expect(viewer).toBeVisible();
    await expect(viewer.getByAltText("aprobacion-movil.png")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(viewer).toBeHidden();

    // Now switch to stale evidence and reload: captures and approval badge must disappear
    staleMode = true;
    await page.reload();
    await expect(card.getByText(/Evidencia desactualizada: se ocultan las capturas/)).toBeVisible();
    await expect(card.getByRole("button", { name: "Ampliar aprobacion-movil.png" })).toHaveCount(0);
    await expect(card.getByText("Candidato aprobado por el Auditor")).toHaveCount(0);
    await expectHealthyView(page, "attention-risk-gate-stale", guard);
  });

  test("renders protected merge governance notice, candidate SHA, and recoverable 409 state", async ({
    page,
  }) => {
    const guard = attachConsoleGuard(page);
    const headSha = "deadbeefcafebabe1234567890abcdef12345678";
    const prUrl = "https://github.com/org/compass-factory/pull/32";
    const approvePayloads: Array<Record<string, unknown>> = [];

    const taskRecord = {
      task_id: "task-gov-32",
      repo_path: "/tmp/synth-factory",
      title: "Proteger fusión de automejoras",
      status: "AWAITING_APPROVAL",
      current_stage: "risk_gate",
      paused_from_stage: null,
      retry_after: null,
      worktree_path: "/tmp/synth-wt-32",
      branch_name: "factory/task-gov-32",
      error: null,
      total_input_tokens: 100,
      total_output_tokens: 50,
      total_cached_tokens: 0,
      total_cost_usd: 0.01,
      created_at: "2026-12-22T12:00:00+00:00",
      updated_at: "2026-12-22T12:05:00+00:00",
      pr_url: prUrl,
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
    };

    const govReceipt = {
      classification: "protected_repo",
      requires_human_merge_approval: true,
      target_repo_identity: "github.com/org/compass-factory",
      candidate_head_sha: headSha,
      candidate_digest: "ab".repeat(32),
      pr_url: prUrl,
      triggered_reasons: ["governance:protected_repo:github.com/org/compass-factory"],
      identity_verified: true,
      approved_by: null,
      decision: "blocked",
      recorded_at: "2026-12-22T12:05:00+00:00",
    };

    await mockApi(page, {
      "GET /api/tasks": () => ({ status: 200, body: { tasks: [taskRecord] } }),
      "GET /api/tasks/task-gov-32": () => ({
        status: 200,
        body: {
          task: taskRecord,
          step_runs: [],
          verification_evidence: {
            stage_id: "check",
            attempt: 1,
            candidate_digest: "ab".repeat(32),
            checks: [{ command: "pytest -q", passed: true, exit_code: 0, duration_sec: 1.0, error_excerpt: null }],
            all_checks_passed: true,
            tampering: {
              flagged: false,
              deleted_test_files: [],
              modified_test_files: [],
              added_skip_markers: [],
              modified_check_configs: [],
              reasons: [],
            },
            risk_level: "high_risk",
            triggered_risk_rules: govReceipt.triggered_reasons,
            exception_summary: null,
            artifacts: [],
            recorded_at: "2026-12-22T12:05:00+00:00",
            evidence_stale: false,
            merge_governance: govReceipt,
          },
          pending_decision: null,
          artifacts: [],
          evidence_stale: false,
          merge_governance: govReceipt,
          approval_summary: {
            change_summary: "Cambio mínimo en gobernanza de fusión.",
            change_summary_missing: false,
            risk_level: "high_risk",
            risk_label: "Riesgo alto · requiere revisión humana",
            risk_rules: [
              {
                code: govReceipt.triggered_reasons[0],
                label: "Repositorio protegido",
                explanation: "El repositorio es de fábrica o arnés; exige autorización humana explícita para esta revisión antes de fusionar.",
              },
            ],
            checks: {
              total: 1,
              passed_count: 1,
              failed_count: 0,
              passed_commands: ["pytest -q"],
              failed_commands: [],
              summary: "1/1 comprobación superada",
            },
            tampering_flagged: false,
            tampering_audit: null,
          },
        },
      }),
      "POST /api/tasks/task-gov-32/approve": (req) => {
        approvePayloads.push((req.bodyJson ?? {}) as Record<string, unknown>);
        return {
          status: 409,
          body: { detail: "Merge authorization invalidated: revision changed." },
        };
      },
    });

    await page.goto("/");
    const card = page.getByRole("article", { name: "Aprobación pendiente: Proteger fusión de automejoras" });
    await expect(card.getByText("Repositorio protegido (fábrica/arnés)")).toBeVisible();
    await expect(card.getByText("deadbeefcafe")).toBeVisible();
    await expectHealthyView(page, "attention-merge-governance", guard);
    await captureMobileEvidence(page, "merge-governance");

    await card.getByRole("button", { name: "Aprobar y mergear" }).click();
    await expect(card.getByRole("alert")).toContainText("revision changed");
    expect(approvePayloads[0]).toEqual({
      merge: true,
      expected_revision: headSha,
      expected_pr_url: prUrl,
    });
  });
});
