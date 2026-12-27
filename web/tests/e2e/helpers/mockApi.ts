import fs from "node:fs";
import path from "node:path";
import type { Page, Request, Route } from "@playwright/test";

export interface RecordedApiRequest {
  method: string;
  pathname: string;
  search: string;
  bodyJson: unknown;
}

export interface MockResponseSpec {
  status?: number;
  body?: unknown;
  headers?: Record<string, string>;
  delayMs?: number;
  abort?: boolean;
}

export type MockRouteHandler =
  | MockResponseSpec
  | ((req: RecordedApiRequest, route: Route, rawRequest: Request) => MockResponseSpec | Promise<MockResponseSpec>);

export type MockApiOverrides = Record<string, MockRouteHandler>;

export interface MockApiController {
  requests: RecordedApiRequest[];
  setOverride: (key: string, handler: MockRouteHandler | undefined) => void;
}

const FIXTURES_DIR = path.resolve(process.cwd(), "tests", "fixtures", "api");

function loadFixture<T>(filename: string): T {
  const fullPath = path.join(FIXTURES_DIR, filename);
  return JSON.parse(fs.readFileSync(fullPath, "utf8")) as T;
}

const DEFAULT_FIXTURES = {
  me: () => loadFixture<Record<string, unknown>>("me.json"),
  contract: () => loadFixture<Record<string, unknown>>("contract-preview.json"),
  meta: () => loadFixture<Record<string, unknown>>("meta.json"),
  metrics: () => loadFixture<Record<string, unknown>>("metrics.json"),
  tasks: () => loadFixture<{ tasks: Array<Record<string, unknown>> }>("tasks.json"),
  taskAdr: () => loadFixture<Record<string, unknown>>("task-adr.json"),
  taskApproval: () => loadFixture<Record<string, unknown>>("task-approval.json"),
  taskRunning: () => loadFixture<Record<string, unknown>>("task-running.json"),
  taskCompleted: () => loadFixture<Record<string, unknown>>("task-completed.json"),
  taskFailed: () => loadFixture<Record<string, unknown>>("task-failed.json"),
  taskDiff: () => loadFixture<Record<string, unknown>>("task-diff.json"),
  taskArtifacts: () => loadFixture<Record<string, unknown>>("task-artifacts.json"),
  discoverySessions: () => loadFixture<{ sessions: Array<Record<string, unknown>> }>("discovery-sessions.json"),
  discoverySession: () => loadFixture<Record<string, unknown>>("discovery-session.json"),
};

function parseBodyJson(req: Request): unknown {
  const raw = req.postData();
  if (!raw) return undefined;
  try {
    return JSON.parse(raw) as unknown;
  } catch {
    return raw;
  }
}

function defaultResponse(method: string, pathname: string, search: string): MockResponseSpec {
  if (method === "GET" && pathname === "/api/bots") {
    return { status: 200, body: { bots: [], mcp_path: "/mcp" } };
  }
  if (method === "GET" && pathname === "/api/bot-proposals") {
    return { status: 200, body: { proposals: [] } };
  }
  if (method === "GET" && pathname === "/api/auth/me") {
    return { status: 200, body: DEFAULT_FIXTURES.me() };
  }
  if (method === "POST" && pathname === "/api/auth/login") {
    return { status: 200, body: { authenticated: true, mode: "session" } };
  }
  if (method === "POST" && pathname === "/api/auth/logout") {
    return { status: 200, body: { authenticated: false } };
  }
  if (method === "GET" && pathname === "/api/chat/status") {
    return { status: 200, body: { enabled: false } };
  }
  if (method === "POST" && pathname === "/api/contracts/preview") {
    return { status: 200, body: DEFAULT_FIXTURES.contract() };
  }
  if (method === "GET" && pathname === "/api/meta") {
    return { status: 200, body: DEFAULT_FIXTURES.meta() };
  }
  if (method === "GET" && pathname === "/api/metrics") {
    return { status: 200, body: DEFAULT_FIXTURES.metrics() };
  }
  if (method === "GET" && pathname === "/api/tasks") {
    const params = new URLSearchParams(search);
    const statusFilter = params.get("status")?.trim().toUpperCase();
    const repoFilter = params.get("repo")?.trim();
    const limitParam = Number(params.get("limit") ?? "100");
    const limit = Number.isFinite(limitParam) && limitParam > 0 ? limitParam : 100;
    const meta = DEFAULT_FIXTURES.meta() as { repos?: Array<{ alias: string; path: string }> };
    const repoPath = repoFilter
      ? meta.repos?.find((r) => r.alias === repoFilter)?.path
      : undefined;
    let items = DEFAULT_FIXTURES.tasks().tasks;
    if (statusFilter) {
      items = items.filter((t) => String(t.status ?? "").toUpperCase() === statusFilter);
    }
    if (repoFilter) {
      items = items.filter((t) => (repoPath ? t.repo_path === repoPath : String(t.repo_path ?? "").endsWith(repoFilter)));
    }
    return { status: 200, body: { tasks: items.slice(0, limit) } };
  }
  if (method === "GET" && pathname === "/api/discovery/sessions") {
    return { status: 200, body: DEFAULT_FIXTURES.discoverySessions() };
  }
  if (method === "GET" && pathname.startsWith("/api/discovery/sessions/")) {
    return { status: 200, body: DEFAULT_FIXTURES.discoverySession() };
  }
  if (method === "GET" && pathname === "/api/backlog") {
    return { status: 200, body: { items: [] } };
  }
  if (method === "GET" && pathname === "/api/events") {
    return {
      status: 200,
      headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
      body: "retry: 60000\n: keepalive\n\n",
    };
  }
  if (method === "GET" && /^\/api\/tasks\/[^/]+\/stream$/.test(pathname)) {
    return {
      status: 200,
      headers: { "content-type": "text/event-stream", "cache-control": "no-cache" },
      body: "retry: 60000\n: keepalive\n\n",
    };
  }
  if (method === "GET" && /^\/api\/tasks\/[^/]+\/diff$/.test(pathname)) {
    return { status: 200, body: DEFAULT_FIXTURES.taskDiff() };
  }
  if (method === "GET" && /^\/api\/tasks\/[^/]+\/artifacts$/.test(pathname)) {
    return { status: 200, body: DEFAULT_FIXTURES.taskArtifacts() };
  }
  const taskMatch = /^\/api\/tasks\/([^/]+)$/.exec(pathname);
  if (method === "GET" && taskMatch) {
    const taskId = decodeURIComponent(taskMatch[1]);
    if (taskId === "task-adr-001") return { status: 200, body: DEFAULT_FIXTURES.taskAdr() };
    if (taskId === "task-approval-002") return { status: 200, body: DEFAULT_FIXTURES.taskApproval() };
    if (taskId === "task-running-003") return { status: 200, body: DEFAULT_FIXTURES.taskRunning() };
    if (taskId === "task-completed-004") return { status: 200, body: DEFAULT_FIXTURES.taskCompleted() };
    if (taskId === "task-failed-005") return { status: 200, body: DEFAULT_FIXTURES.taskFailed() };
    return { status: 404, body: { detail: `Task '${taskId}' not found.` } };
  }
  return { status: 404, body: { detail: `Unhandled mocked route ${method} ${pathname}` } };
}

export async function mockApi(
  page: Page,
  initialOverrides: MockApiOverrides = {},
): Promise<MockApiController> {
  const overrides = new Map<string, MockRouteHandler>(Object.entries(initialOverrides));
  const requests: RecordedApiRequest[] = [];

  await page.route("**/api/**", async (route) => {
    const rawRequest = route.request();
    const url = new URL(rawRequest.url());
    const recorded: RecordedApiRequest = {
      method: rawRequest.method(),
      pathname: url.pathname,
      search: url.search,
      bodyJson: parseBodyJson(rawRequest),
    };
    requests.push(recorded);

    const override =
      overrides.get(`${recorded.method} ${recorded.pathname}`) ?? overrides.get(recorded.pathname);
    const spec =
      typeof override === "function"
        ? await override(recorded, route, rawRequest)
        : override ?? defaultResponse(recorded.method, recorded.pathname, recorded.search);

    if (spec.delayMs && spec.delayMs > 0) {
      await new Promise((resolve) => setTimeout(resolve, spec.delayMs));
    }

    if (spec.abort) {
      await route.abort("failed");
      return;
    }

    const headers = spec.headers ?? {};
    const contentType = headers["content-type"] ?? headers["Content-Type"];
    if (contentType && contentType.includes("text/event-stream")) {
      await route.fulfill({
        status: spec.status ?? 200,
        headers,
        body: typeof spec.body === "string" ? spec.body : "",
      });
      return;
    }

    if (typeof spec.body === "string") {
      await route.fulfill({
        status: spec.status ?? 200,
        headers,
        body: spec.body,
      });
      return;
    }

    await route.fulfill({
      status: spec.status ?? 200,
      headers,
      json: spec.body ?? {},
    });
  });

  return {
    requests,
    setOverride(key, handler) {
      if (handler === undefined) {
        overrides.delete(key);
      } else {
        overrides.set(key, handler);
      }
    },
  };
}
