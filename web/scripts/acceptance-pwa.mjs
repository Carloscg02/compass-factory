// Evaluate an already-built, disposable dist directory without starting the worker.
import { chromium } from "@playwright/test";
import { preview } from "vite";

const scenario = process.argv[2] ?? "mobile-login";

const SYNTHETIC_CRITERION = "Criterio sintético verificado en entorno desechable.";
const SYNTHETIC_TASK = {
  task_id: "eval-task-1",
  repo_path: "/tmp/eval-repo",
  title: "Validación sintética de PWA",
  status: "COMPLETED",
  current_stage: "risk_gate",
  paused_from_stage: null,
  retry_after: null,
  worktree_path: null,
  branch_name: null,
  error: null,
  total_input_tokens: 0,
  total_output_tokens: 0,
  total_cached_tokens: 0,
  total_cost_usd: 0,
  created_at: "2026-12-13T00:00:00+00:00",
  updated_at: "2026-12-13T00:00:00+00:00",
  pr_url: null,
  context_brief: null,
  pause_after_spec: false,
  pending_decision_json: null,
  depends_on_task_id: null,
  workflow_name: "odd",
  model_preset: null,
  role_overrides_json: null,
  verification_evidence_json: null,
  source_issue_number: null,
  source_issue_url: null,
  pending_decision: null,
  verification_evidence: {
    stage_id: "verify",
    checks: [
      {
        command: "pytest",
        passed: true,
        exit_code: 0,
        duration_sec: 1.0,
        error_excerpt: null,
      },
    ],
    all_checks_passed: true,
    tampering: {
      flagged: false,
      deleted_test_files: [],
      modified_test_files: [],
      added_skip_markers: [],
      modified_check_configs: [],
      reasons: [],
    },
    risk_level: "low_risk",
    triggered_risk_rules: [],
    exception_summary: null,
    artifacts: [],
    recorded_at: "2026-12-13T00:00:00Z",
    acceptance: {
      mode: "shadow",
      status: "pass",
      fingerprint: "eval-synthetic-fingerprint",
      candidate: "eval-synthetic-candidate",
      results: [
        {
          id: "synthetic-acceptance",
          criterion: SYNTHETIC_CRITERION,
          status: "pass",
          duration_sec: 0.2,
          reason: "Observed stdout matched the expected output.",
        },
      ],
    },
  },
};

function buildSyntheticApiHandler(origin) {
  let authed = false;
  return async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== origin) return route.abort();
    if (!url.pathname.startsWith("/api/")) return route.continue();

    if (req.method() === "GET" && url.pathname === "/api/auth/me") {
      return route.fulfill({
        status: authed ? 200 : 401,
        json: authed
          ? { authenticated: true, mode: "session" }
          : { detail: "Authentication required." },
      });
    }
    if (req.method() === "POST" && url.pathname === "/api/auth/login") {
      authed = true;
      return route.fulfill({ status: 200, json: { authenticated: true, mode: "session" } });
    }
    if (!authed) {
      return route.fulfill({ status: 401, json: { detail: "Authentication required." } });
    }
    if (url.pathname === "/api/meta") {
      return route.fulfill({
        status: 200,
        json: {
          repos: [{ alias: "eval-repo", path: "/tmp/eval-repo" }],
          workflows: [],
          default_workflow: "odd",
          presets: {},
          model_catalog: {},
          registered_runners: [],
          effective_settings: { active_preset: null, roles: {} },
        },
      });
    }
    if (url.pathname === "/api/tasks") {
      return route.fulfill({ status: 200, json: { tasks: [SYNTHETIC_TASK] } });
    }
    if (url.pathname === `/api/tasks/${SYNTHETIC_TASK.task_id}`) {
      return route.fulfill({
        status: 200,
        json: {
          task: SYNTHETIC_TASK,
          step_runs: [],
          verification_evidence: SYNTHETIC_TASK.verification_evidence,
          pending_decision: null,
          artifacts: [],
        },
      });
    }
    if (url.pathname === `/api/tasks/${SYNTHETIC_TASK.task_id}/artifacts`) {
      return route.fulfill({ status: 200, json: { task_id: SYNTHETIC_TASK.task_id, artifacts: [] } });
    }
    if (url.pathname === `/api/tasks/${SYNTHETIC_TASK.task_id}/diff`) {
      return route.fulfill({ status: 200, json: { task_id: SYNTHETIC_TASK.task_id, diff: "" } });
    }
    if (url.pathname === "/api/events") {
      return route.fulfill({
        status: 200,
        headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
        body: "retry: 60000\n: keepalive\n\n",
      });
    }
    if (url.pathname === "/api/backlog") {
      return route.fulfill({ status: 200, json: { items: [] } });
    }
    if (url.pathname === "/api/discovery/sessions") {
      return route.fulfill({ status: 200, json: { sessions: [] } });
    }
    return route.fulfill({ status: 404, json: { detail: "Not found" } });
  };
}

async function runMobileLogin(page, origin) {
  const response = await page.goto(origin + "/login");
  const status = response ? response.status() : 0;
  const ready = await page.getByRole("button", { name: "Entrar" })
    .waitFor({ state: "visible", timeout: 3000 }).then(() => true, () => false);
  const input = page.getByLabel("Token de acceso");
  const editable = ready ? await input.isEditable().catch(() => false) : false;
  return `${status} ${ready && editable ? "login-ready" : "unavailable"}`;
}

async function runSessionEvidence(page, origin) {
  const manifestRes = await page.request.get(origin + "/manifest.webmanifest").catch(() => null);
  const manifestJson = manifestRes && manifestRes.status() === 200
    ? await manifestRes.json().catch(() => null)
    : null;
  if (!manifestRes || manifestRes.status() !== 200 || manifestJson?.short_name !== "kband") {
    return `${manifestRes ? manifestRes.status() : 0} unavailable`;
  }

  const response = await page.goto(`${origin}/tasks/${SYNTHETIC_TASK.task_id}/evidence`);
  const status = response ? response.status() : 0;
  const ready = await page.getByRole("button", { name: "Entrar" })
    .waitFor({ state: "visible", timeout: 3000 }).then(() => true, () => false);
  if (!ready) {
    return `${status} unavailable`;
  }

  await page.getByLabel("Token de acceso").fill("synthetic-eval-token");
  await page.getByRole("button", { name: "Entrar" }).click();

  const criterionVisible = await page.getByText(SYNTHETIC_CRITERION)
    .waitFor({ state: "visible", timeout: 3000 }).then(() => true, () => false);
  const headingVisible = await page.getByRole("heading", { name: "Aceptación funcional" })
    .isVisible().catch(() => false);
  const noOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth,
  ).catch(() => false);

  return `${status} ${criterionVisible && headingVisible && noOverflow ? "evidence-ready" : "unavailable"}`;
}

const server = await preview({
  root: process.cwd(),
  configFile: false,
  envFile: false,
  logLevel: "silent",
  build: { outDir: "." },
  preview: { host: "127.0.0.1", port: 0 },
});

let browser;
try {
  const origin = "http://127.0.0.1:" + server.httpServer.address().port;
  browser = await chromium.launch();
  const page = await browser.newPage({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
    serviceWorkers: "block",
  });
  await page.route("**/*", buildSyntheticApiHandler(origin));

  if (scenario === "mobile-login") {
    console.log(await runMobileLogin(page, origin));
  } else if (scenario === "session-evidence") {
    console.log(await runSessionEvidence(page, origin));
  } else {
    throw new Error(`Unknown PWA acceptance scenario: ${scenario}`);
  }
} catch (error) {
  console.error(error.message);
  process.exitCode = 125;
} finally {
  await browser?.close();
  await server.close();
}
