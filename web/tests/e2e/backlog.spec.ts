import { expect, test } from "@playwright/test";
import { attachConsoleGuard, expectHealthyView } from "./helpers/agentEyes";
import { mockApi } from "./helpers/mockApi";

interface MockBacklogItem {
  item_id: string;
  repo_alias: string;
  repo_path: string;
  parent_id: string | null;
  kind: "feature" | "phase";
  title: string;
  summary: string;
  details_md: string;
  priority: "P0" | "P1" | "P2" | "P3";
  status: "OPEN" | "IN_DISCOVERY" | "QUEUED" | "DONE" | "ARCHIVED";
  position: number;
  discovery_session_id: string | null;
  task_id: string | null;
  source_key: string | null;
  created_at: string;
  updated_at: string;
  task_status: string | null;
  discovery_status: string | null;
}

test.describe("Backlog space & Discovery integration", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`creates phase/feature, discusses in Discovery, saves back and launches to factory in ${theme}`, async ({
      page,
    }) => {
      await page.addInitScript((t) => localStorage.setItem("kband.theme", t), theme);

      const items: MockBacklogItem[] = [];
      let nextItemSeq = 1;

      const session = {
        session_id: "disc-bl-01",
        chat_id: 0,
        repo_alias: "alpha",
        repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
        initial_idea: "Spec inicial desde Backlog",
        status: "ACTIVE",
        turns: [
          {
            role: "user",
            content: "Spec inicial desde Backlog",
            created_at: "2026-12-12T10:00:00Z",
          },
          {
            role: "assistant",
            content: "He analizado el repositorio y propongo los criterios de aceptación.",
            created_at: "2026-12-12T10:00:05Z",
          },
        ],
        latest_brief: "Title: Spec inicial desde Backlog\nCriterios consensuados.",
        created_task_id: null as string | null,
        backlog_item_id: null as string | null,
        latest_split: [] as Array<{
          title: string;
          summary: string;
          details_md: string;
          priority: "P0" | "P1" | "P2" | "P3";
        }>,
        total_input_tokens: 180,
        total_output_tokens: 90,
        total_cached_tokens: 0,
        total_cost_usd: 0.005,
        created_at: "2026-12-12T10:00:00Z",
        updated_at: "2026-12-12T10:00:05Z",
      };

      const launchedTask = {
        task_id: "task-bl-901",
        repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
        title: "Spec A: Auditoría",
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
        created_at: "2026-12-12T10:05:00Z",
        updated_at: "2026-12-12T10:05:00Z",
        pr_url: null,
        context_brief: "Criterios consensuados.",
        pause_after_spec: false,
        pending_decision_json: null,
        depends_on_task_id: null,
        workflow_name: "odd",
        model_preset: "balanced" as string | null,
        role_overrides_json: null,
        verification_evidence_json: null,
        source_issue_number: null,
        source_issue_url: null,
        verification_evidence: null,
        pending_decision: null,
      };

      const controller = await mockApi(page, {
        "GET /api/backlog": () => ({
          status: 200,
          body: { items },
        }),
        "POST /api/backlog": (req) => {
          const body = req.bodyJson as {
            repo_alias: string;
            title: string;
            kind?: "feature" | "phase";
            parent_id?: string | null;
            summary?: string;
            details_md?: string;
            priority?: "P0" | "P1" | "P2" | "P3";
          };
          const created: MockBacklogItem = {
            item_id: `bl-e2e-${nextItemSeq++}`,
            repo_alias: body.repo_alias,
            repo_path: "/tmp/kband-fixtures-gvzp2m8o/repo-alpha",
            parent_id: body.parent_id ?? null,
            kind: body.kind ?? "feature",
            title: body.title,
            summary: body.summary ?? "",
            details_md: body.details_md ?? "",
            priority: body.priority ?? "P2",
            status: "OPEN",
            position: items.length,
            discovery_session_id: null,
            task_id: null,
            source_key: null,
            created_at: "2026-12-12T10:00:00Z",
            updated_at: "2026-12-12T10:00:00Z",
            task_status: null,
            discovery_status: null,
          };
          items.push(created);
          return {
            status: 201,
            body: { item: created, children: [] },
          };
        },
        "GET /api/discovery/sessions": () => ({
          status: 200,
          body: { sessions: [session] },
        }),
        "GET /api/discovery/sessions/disc-bl-01": () => ({
          status: 200,
          body: { session },
        }),
        "POST /api/discovery/sessions/disc-bl-01/save-backlog": () => {
          const target = items.find((i) => i.item_id === session.backlog_item_id) ?? items[0];
          target.details_md = session.latest_brief;
          target.status = "OPEN";
          return {
            status: 200,
            body: { item: target, session },
          };
        },
        "GET /api/tasks/task-bl-901": () => ({
          status: 200,
          body: {
            task: launchedTask,
            step_runs: [],
            verification_evidence: null,
            pending_decision: null,
            artifacts: [],
          },
        }),
        "GET /api/tasks/task-bl-901/stream": {
          status: 200,
          headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
          body: "retry: 60000\n: keepalive\n\n",
        },
      });

      const registerItemRoutes = (itemId: string) => {
        controller.setOverride(`GET /api/backlog/${itemId}`, () => {
          const item = items.find((i) => i.item_id === itemId);
          if (!item) return { status: 404, body: { detail: "Not found" } };
          const children =
            item.kind === "phase" ? items.filter((c) => c.parent_id === item.item_id) : [];
          return { status: 200, body: { item, children } };
        });
        controller.setOverride(`POST /api/backlog/${itemId}/discuss`, () => {
          const item = items.find((i) => i.item_id === itemId)!;
          item.status = "IN_DISCOVERY";
          item.discovery_session_id = session.session_id;
          item.discovery_status = "ACTIVE";
          session.backlog_item_id = item.item_id;
          session.initial_idea = item.title;
          return {
            status: 200,
            body: { item, session, reply: "Revisemos la spec." },
          };
        });
        controller.setOverride(`POST /api/backlog/${itemId}/launch`, (req) => {
          const body = req.bodyJson as { workflow_name?: string; model_preset?: string };
          const item = items.find((i) => i.item_id === itemId)!;
          item.status = "QUEUED";
          item.task_id = launchedTask.task_id;
          item.task_status = "QUEUED";
          launchedTask.title = item.title;
          launchedTask.workflow_name = body.workflow_name ?? "sdd";
          launchedTask.model_preset = body.model_preset ?? null;
          return {
            status: 200,
            body: { item, task: launchedTask },
          };
        });
      };

      const guard = attachConsoleGuard(page);
      await page.goto("/");

      // Navigate to Backlog via spaces nav
      const nav = page.getByRole("navigation", { name: "Espacios" });
      await nav.getByRole("link", { name: "Backlog" }).click();
      await expect(page).toHaveURL(/\/backlog$/);
      await expect(page.getByRole("heading", { level: 1, name: "Backlog" })).toBeVisible();
      await expectHealthyView(page, `backlog-empty-${theme}`, guard);

      // 1. Create a Phase
      await page.getByRole("button", { name: /Nueva idea/i }).first().click();
      let dialog = page.getByRole("dialog");
      await dialog.getByLabel("Tipo").selectOption("phase");
      await dialog.getByLabel("Prioridad").selectOption("P1");
      await dialog.getByLabel("Título").fill("Fase 5: Observabilidad");
      await dialog.getByLabel("Resumen").fill("Métricas y auditoría");
      registerItemRoutes("bl-e2e-1");
      await dialog.getByRole("button", { name: "Crear ítem" }).click();

      await expect(page).toHaveURL(/\/backlog\/bl-e2e-1$/);
      await expect(page.getByRole("heading", { level: 2, name: "Fase 5: Observabilidad" })).toBeVisible();
      await expectHealthyView(page, `backlog-phase-${theme}`, guard);

      // 2. Create a child Feature inside that Phase
      await page.getByRole("button", { name: "+ Añadir spec" }).click();
      dialog = page.getByRole("dialog");
      await dialog.getByLabel("Prioridad").selectOption("P0");
      await dialog.getByLabel("Título").fill("Spec A: Auditoría");
      await dialog.getByLabel("Detalles (Markdown)").fill("## Alcance\n- Endpoint de auditoría");
      registerItemRoutes("bl-e2e-2");
      await dialog.getByRole("button", { name: "Crear ítem" }).click();

      // Navigate into the newly created child feature
      await page.getByRole("link", { name: /Spec A: Auditoría/i }).first().click();
      await expect(page).toHaveURL(/\/backlog\/bl-e2e-2$/);
      await expect(page.getByRole("heading", { level: 2, name: "Spec A: Auditoría" })).toBeVisible();
      await expectHealthyView(page, `backlog-feature-${theme}`, guard);

      // 3. Discuss in Discovery -> Save back to Backlog
      await page.getByRole("button", { name: "Discutir en Discovery" }).click();
      await expect(page).toHaveURL(/\/discovery\/disc-bl-01$/);
      await expect(page.getByRole("button", { name: "Guardar en Backlog" })).toBeVisible();

      await page.getByRole("button", { name: "Guardar en Backlog" }).click();
      await expect(page.getByText(/Guardado en Backlog/i)).toBeVisible();
      await expectHealthyView(page, `discovery-save-backlog-${theme}`, guard);

      // Return to Backlog detail via confirmation link
      await page.getByRole("link", { name: "Ver en Backlog" }).click();
      await expect(page).toHaveURL(/\/backlog\/bl-e2e-2$/);
      await expect(page.getByText("Criterios consensuados.")).toBeVisible();

      // 4. Launch to factory with workflow & preset
      await page.getByRole("button", { name: "Lanzar a fábrica" }).click();
      const launchDialog = page.getByRole("dialog");
      await launchDialog.getByLabel("Workflow").selectOption("odd");
      await launchDialog.getByLabel("Preset de modelo").selectOption("balanced");
      await launchDialog.getByLabel("Runner (builder)").selectOption("codex");
      const model = launchDialog.getByLabel("Modelo (builder)");
      await expect(model.locator("option")).toHaveText(["Por defecto", "default", "gpt-6-luna"]);
      const reasoning = launchDialog.getByLabel("Razonamiento (builder)");
      await expect(reasoning.locator("option")).toHaveText([
        "Automático", "Ligero", "Medio", "Alto", "Muy alto",
      ]);
      await reasoning.selectOption("low");
      await model.selectOption("gpt-6-luna");
      await expect(reasoning).toHaveValue("low");
      await expectHealthyView(page, `backlog-codex-${theme}`, guard);
      await launchDialog.getByRole("button", { name: "Confirmar y lanzar" }).click();

      await expect(page).toHaveURL(/\/tasks\/task-bl-901\/thread$/);
      expect(controller.requests.find((r) => r.pathname.endsWith("/launch"))?.bodyJson).toMatchObject({
        role_overrides: { builder: { runner: "codex", model: "gpt-6-luna@low" } },
      });
      await expectHealthyView(page, `backlog-launched-task-${theme}`, guard);
    });
  }
});
