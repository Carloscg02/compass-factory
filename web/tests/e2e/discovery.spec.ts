import { expect, test } from "@playwright/test";
import contract from "../fixtures/api/contract-preview.json" with { type: "json" };
import session from "../fixtures/api/discovery-session.json" with { type: "json" };
import completed from "../fixtures/api/task-completed.json" with { type: "json" };
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

test.describe("Discovery space", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`renders list, session chat, SSE thinking, 409 draft preservation, launch & discard in ${theme}`, async ({
      page,
    }, testInfo) => {
      await page.addInitScript((t) => localStorage.setItem("kband.theme", t), theme);

      let conflictNext = true;
      let discarded = false;

      const baseSession = {
        session_id: "disc-b38c6153",
        chat_id: 0,
        repo_alias: "alpha",
        repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
        initial_idea: "Panel de metricas por repo",
        status: "ACTIVE",
        turns: [
          {
            role: "user",
            content: "Panel de metricas por repo",
            created_at: "2026-12-11T08:48:35.536853+00:00",
          },
          {
            role: "assistant",
            content:
              "He revisado el repositorio y detecto dos puntos clave.\n\n- El modulo principal requiere endpoints REST.\n- Conviene validar cobertura antes de abrir PR.",
            created_at: "2026-12-11T08:48:35.537275+00:00",
          },
        ],
        latest_brief: "Title: Panel de metricas\nAdd metrics table by workflow.",
        created_task_id: null as string | null,
        backlog_item_id: null as string | null,
        latest_split: [],
        total_input_tokens: 240,
        total_output_tokens: 128,
        total_cached_tokens: 32,
        total_cost_usd: 0.0084,
        created_at: "2026-12-11T08:48:35.536376+00:00",
        updated_at: "2026-12-11T08:48:35.554062+00:00",
      };

      const controller = await mockApi(page, {
        "GET /api/discovery/sessions": () => ({
          status: 200,
          body: {
            sessions: [
              {
                ...baseSession,
                status: discarded ? "DISCARDED" : baseSession.status,
              },
            ],
          },
        }),
        "GET /api/discovery/sessions/disc-b38c6153": () => ({
          status: 200,
          body: {
            session: {
              ...baseSession,
              status: discarded ? "DISCARDED" : baseSession.status,
            },
          },
        }),
        "POST /api/discovery/sessions/disc-b38c6153/messages": (req) => {
          if (conflictNext) {
            conflictNext = false;
            return {
              status: 409,
              body: { detail: "Discovery session 'disc-b38c6153' already has a turn in flight." },
            };
          }
          const body = req.bodyJson as { message: string };
          baseSession.turns.push(
            {
              role: "user",
              content: body.message,
              created_at: new Date().toISOString(),
            },
            {
              role: "assistant",
              content: "Entendido, añado el desglose por workflow.",
              created_at: new Date().toISOString(),
            },
          );
          return {
            status: 200,
            body: {
              session: baseSession,
              reply: "Entendido, añado el desglose por workflow.",
            },
          };
        },
        "POST /api/discovery/sessions/disc-b38c6153/confirm": () => ({
          status: 200,
          body: {
            session: { ...baseSession, status: "CONFIRMED", created_task_id: "task-launch-01" },
            task: {
              task_id: "task-launch-01",
              repo_path: baseSession.repo_path,
              title: baseSession.initial_idea,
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
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
              pr_url: null,
              context_brief: baseSession.latest_brief,
              pause_after_spec: true,
              pending_decision_json: null,
              depends_on_task_id: null,
              workflow_name: "odd",
              model_preset: "balanced",
              role_overrides_json: null,
              verification_evidence_json: null,
              source_issue_number: null,
              source_issue_url: null,
              verification_evidence: null,
              pending_decision: null,
            },
          },
        }),
        "POST /api/discovery/sessions/disc-b38c6153/discard": () => {
          discarded = true;
          return {
            status: 200,
            body: {
              session: { ...baseSession, status: "DISCARDED" },
            },
          };
        },
        "GET /api/events": {
          status: 200,
          delayMs: 200,
          headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
          body: [
            "retry: 60000",
            "id: 10",
            "event: discovery_turn_started",
            `data: ${JSON.stringify({
              event_type: "discovery_turn_started",
              task_id: "disc-b38c6153",
              repo_path: baseSession.repo_path,
              title: baseSession.initial_idea,
              status: "RUNNING",
              stage_id: "discovery",
              total_cost_usd: 0,
              message: "Starting discovery turn",
              created_at: new Date().toISOString(),
            })}`,
            "",
            "",
          ].join("\n"),
        },
      });

      const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [409] });
      await page.goto("/discovery");

      await expect(page.getByRole("heading", { level: 1, name: "Discovery" })).toBeVisible();
      await expect(page.getByText("Panel de metricas por repo")).toBeVisible();
      await expectHealthyView(page, `discovery-list-${theme}`, guard);

      // Open session
      await page.getByRole("link", { name: /Panel de metricas por repo/ }).click();
      await expect(page).toHaveURL(/\/discovery\/disc-b38c6153$/);

      if (testInfo.project.name === "mobile") {
        await expect(page.getByRole("button", { name: "Volver a sesiones" })).toBeVisible();
      }

      // SSE discovery_turn_started shows Pensando…
      await expect(page.getByText("Pensando…")).toBeVisible();

      // Switch SSE to discovery_turn_completed on reconnect or force clear by delivering completed
      controller.setOverride("GET /api/events", {
        status: 200,
        headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
        body: [
          "retry: 60000",
          "id: 11",
          "event: discovery_turn_completed",
          `data: ${JSON.stringify({
            event_type: "discovery_turn_completed",
            task_id: "disc-b38c6153",
            repo_path: baseSession.repo_path,
            title: baseSession.initial_idea,
            status: "COMPLETED",
            stage_id: "discovery",
            total_cost_usd: 0.0084,
            message: "Discovery turn completed",
            created_at: new Date().toISOString(),
          })}`,
          "",
          "",
        ].join("\n"),
      });

      // Reload once to receive completed SSE cleanly and verify populated chat without Pensando…
      await page.reload();
      await expect(page.getByText("Brief actual")).toBeVisible();
      await expect(page.getByText("Pensando…")).toHaveCount(0);
      await expectHealthyView(page, `discovery-chat-${theme}`, guard);

      // 409 conflict preserves draft text
      const input = page.getByLabel("Mensaje de Discovery");
      await input.fill("Incluye desglose por workflow");
      await page.getByRole("button", { name: "Enviar" }).click();
      await expect(page.getByRole("alert")).toContainText("Hay un turno en curso en esta sesión");
      await expect(input).toHaveValue("Incluye desglose por workflow");

      // Retry succeeds and clears draft
      await page.getByRole("button", { name: "Enviar" }).click();
      await expect(page.getByText("Entendido, añado el desglose por workflow.")).toBeVisible();
      await expect(input).toHaveValue("");

      // LaunchSheet confirm sends payload and navigates to task thread
      await page.getByRole("button", { name: "Lanzar a fábrica" }).click();
      await page.getByRole("button", { name: "Opciones de ejecución" }).click();
      await page.getByLabel("Workflow").selectOption("odd");
      await page.getByLabel("Preset de modelo").selectOption("balanced");
      await page.getByRole("switch", { name: /Pausar tras explore/i }).click();
      await page.getByRole("button", { name: "Lanzar", exact: true }).click();

      await expect(page).toHaveURL(/\/tasks\/task-launch-01\/thread$/);
      const confirmReq = controller.requests.find(
        (r) => r.method === "POST" && r.pathname === "/api/discovery/sessions/disc-b38c6153/confirm",
      );
      expect(confirmReq?.bodyJson).toEqual({
        workflow_name: "odd",
        model_preset: "balanced",
        role_overrides: null,
        pause_after_spec: true,
        contract: expect.objectContaining({ digest: "d1", source_rev: "r1", confirm: true }),
      });

      // Go back to discovery session to test discard flow
      await page.goto("/discovery/disc-b38c6153");
      await page.getByRole("button", { name: "Descartar" }).click();
      await page.getByRole("button", { name: "Confirmar descarte" }).click();
      await expect(page.getByText("Sesión descartada.")).toBeVisible();
    });
  }

  test("handles Loading, Empty and Error states cleanly", async ({ page }) => {
    let failSessions = true;
    await mockApi(page, {
      "GET /api/discovery/sessions": () => {
        if (failSessions) {
          return { status: 500, delayMs: 200, body: { detail: "Discovery store offline" } };
        }
        return { status: 200, body: { sessions: [] } };
      },
    });

    const guard = attachConsoleGuard(page, { ignoreResourceStatuses: [500] });
    await page.goto("/discovery");

    await expect(page.getByRole("status", { name: /Cargando sesiones de Discovery/ })).toBeVisible();
    await expect(page.getByRole("alert")).toContainText("Discovery store offline");

    failSessions = false;
    await page.getByRole("button", { name: "Reintentar" }).click();

    await expect(page.getByText("Sin sesiones de Discovery")).toBeVisible();
    await expectHealthyView(page, "discovery-empty", guard);
  });

  test("an incomplete Discovery contract requires an explicit assisted launch", async ({ page }) => {
    const id = session.session.session_id;
    const confirmUrl = `/api/discovery/sessions/${id}/confirm`;
    const terms = {
      ...contract.terms,
      resultado: "",
      criterios: [],
      alcance: { permitir: [], prohibir: [] },
    };
    const controller = await mockApi(page, {
      [`GET /api/discovery/sessions/${id}`]: {
        body: {
          session: {
            ...session.session,
            status: "ACTIVE",
            latest_brief: null,
            has_contract_draft: false,
            turns: [
              session.session.turns[0],
              { ...session.session.turns[1], content: "Listo para lanzar" },
            ],
          },
        },
      },
      "POST /api/contracts/preview": (request) => ({
        body: {
          ...contract,
          terms: (request.bodyJson as { terms?: object }).terms ?? terms,
          gaps: ["Falta al menos un criterio esencial."],
          notes: ["Discovery todavía no ha preparado el contrato."],
        },
      }),
      [`POST ${confirmUrl}`]: { body: { ...session, task: completed.task } },
    });
    const guard = attachConsoleGuard(page);
    await page.goto(`/discovery/${id}`);
    await expect(page.getByText("Discovery aún no ha preparado un contrato.")).toBeVisible();
    await page.getByRole("button", { name: "Lanzar a fábrica" }).click();
    const dialog = page.getByRole("dialog");
    const assisted = dialog.getByRole("button", { name: "Lanzar en modo asistido" });
    await expect(dialog.getByText("Contrato incompleto")).toBeVisible();
    await expect(dialog.getByText("Falta al menos un criterio esencial.")).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Lanzar", exact: true })).toHaveCount(0);
    await expect(assisted).toBeInViewport({ ratio: 1 });
    await expectHealthyView(page, "discovery-assisted-launch", guard);

    await dialog.getByRole("button", { name: "Ver y editar los detalles" }).click();
    const resultado = "El historial avisa de las dependencias ausentes.";
    await dialog.getByLabel("Resultado esperado").fill(resultado);
    await dialog.getByRole("button", { name: "Lanzar", exact: true }).click();
    await expect(assisted).toBeEnabled();
    expect(controller.requests.some((r) => r.pathname === confirmUrl)).toBe(false);
    await assisted.click();
    await expect.poll(() =>
      controller.requests.find((r) => r.pathname === confirmUrl)?.bodyJson,
    ).toMatchObject({ contract: { terms: { ...terms, resultado }, confirm: false } });
  });

  test("hides launch for active phase Discovery and shows task link for historical confirmation", async ({ page }) => {
    const phaseSession = {
      session_id: "disc-phase-3",
      chat_id: 0,
      repo_alias: "alpha",
      repo_path: "/tmp/repo-alpha",
      initial_idea: "Bloque 3 · Autonomía verificable desde Discovery hasta el despliegue",
      status: "ACTIVE",
      turns: [
        { role: "assistant", content: "Propongo dividir esta fase en specs.", created_at: "2026-12-12T10:00:00Z" },
      ],
      latest_brief: null,
      created_task_id: null,
      backlog_item_id: "bl-phase-3",
      backlog_item_kind: "phase",
      latest_split: [],
      total_input_tokens: 100,
      total_output_tokens: 50,
      total_cached_tokens: 0,
      total_cost_usd: 0.002,
      created_at: "2026-12-12T10:00:00Z",
      updated_at: "2026-12-12T10:00:00Z",
    };
    const historicalSession = {
      ...phaseSession,
      session_id: "disc-hist-32",
      initial_idea: "Recuperación histórica de 3.2",
      status: "CONFIRMED",
      created_task_id: "task-hist-32",
      backlog_item_id: "bl-hist-32",
      backlog_item_kind: "feature",
    };
    await mockApi(page, {
      "GET /api/backlog": { status: 200, body: { items: [] } },
      "GET /api/discovery/sessions/disc-phase-3": { status: 200, body: { session: phaseSession } },
      "GET /api/discovery/sessions/disc-hist-32": { status: 200, body: { session: historicalSession } },
    });

    const guard = attachConsoleGuard(page);
    await page.goto("/discovery/disc-phase-3");
    await expect(page.getByRole("button", { name: "Guardar en Backlog" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Lanzar a fábrica" })).toHaveCount(0);
    await expect(page.getByText(/Las fases se dividen en specs hijas/i)).toBeVisible();
    await expectHealthyView(page, "discovery-phase-no-launch", guard);

    await page.goto("/discovery/disc-hist-32");
    await expect(page.getByRole("button", { name: "Lanzar a fábrica" })).toHaveCount(0);
    const taskLink = page.getByRole("link", { name: "Ver tarea" });
    await expect(taskLink).toHaveAttribute("href", "/tasks/task-hist-32/thread");
    await expectHealthyView(page, "discovery-historical-confirmed", guard);
  });
});
