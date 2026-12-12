import { QueryClient } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { ApiError, request } from "@/api/client";
import {
  applyDiscoverySplit,
  approveTask,
  artifactUrl,
  askTask,
  cancelTask,
  confirmDiscoverySession,
  createBacklogItem,
  createDiscoverySession,
  createTask,
  decideTask,
  deleteBacklogItem,
  discardDiscoverySession,
  discussBacklogItem,
  feedbackTask,
  getBacklogItem,
  getDiscoverySession,
  getMe,
  getMeta,
  getMetrics,
  getTask,
  getTaskDiff,
  importBacklogMarkdown,
  launchBacklogItem,
  listBacklogItems,
  listDiscoverySessions,
  listTaskArtifacts,
  listTasks,
  login,
  logout,
  patchModelSettings,
  postDiscoveryMessage,
  saveDiscoveryToBacklog,
  updateBacklogItem,
} from "@/api/endpoints";
import { queryKeys } from "@/api/keys";
import { createAppQueryClient } from "@/api/queryClient";
import meFixture from "../fixtures/api/me.json";
import metaFixture from "../fixtures/api/meta.json";
import metricsFixture from "../fixtures/api/metrics.json";
import taskAdrFixture from "../fixtures/api/task-adr.json";
import tasksFixture from "../fixtures/api/tasks.json";
import { server } from "./msw/server";

describe("api/client & endpoints", () => {
  it("sends credentials: include and JSON headers, returning parsed JSON", async () => {
    let capturedContentType: string | null = null;
    let capturedCredentials: RequestCredentials | undefined;

    server.use(
      http.post("/api/auth/login", async ({ request: req }) => {
        capturedContentType = req.headers.get("content-type");
        capturedCredentials = req.credentials;
        const body = (await req.json()) as { token: string };
        return HttpResponse.json({ authenticated: body.token === "secret", mode: "session" });
      }),
    );

    const res = await login("secret");
    expect(res).toEqual({ authenticated: true, mode: "session" });
    expect(capturedContentType).toBe("application/json");
    expect(capturedCredentials).toBe("include");
  });

  it("parses FastAPI string detail and Pydantic validation array into ApiError", async () => {
    server.use(
      http.get("/api/auth/me", () => HttpResponse.json({ detail: "Authentication required." }, { status: 401 })),
      http.post("/api/tasks", () =>
        HttpResponse.json(
          {
            detail: [
              { loc: ["body", "title"], msg: "String should have at least 1 character", type: "string_too_short" },
            ],
          },
          { status: 422 },
        ),
      ),
    );

    await expect(getMe()).rejects.toMatchObject({
      name: "ApiError",
      status: 401,
      detail: "Authentication required.",
    });

    try {
      await createTask({ repo_alias: "alpha", title: "" });
      expect.unreachable("Expected ApiError");
    } catch (err) {
      expect(err).toBeInstanceOf(ApiError);
      const apiErr = err as ApiError;
      expect(apiErr.status).toBe(422);
      expect(apiErr.detail).toContain("title");
      expect(apiErr.detail).toContain("String should have at least 1 character");
    }
  });

  it("handles 204 and empty responses safely", async () => {
    server.use(
      http.post("/api/empty-204", () => new HttpResponse(null, { status: 204 })),
      http.get("/api/empty-200", () => new HttpResponse("", { status: 200 })),
    );

    await expect(request<void>("/empty-204", { method: "POST" })).resolves.toBeUndefined();
    await expect(request<void>("/empty-200")).resolves.toBeUndefined();
  });

  it("encodes query params and artifact path segments safely", async () => {
    const requestedUrls: string[] = [];
    server.use(
      http.get("/api/auth/me", () => HttpResponse.json(meFixture)),
      http.post("/api/auth/logout", () => HttpResponse.json({ authenticated: false })),
      http.get("/api/meta", () => HttpResponse.json(metaFixture)),
      http.patch("/api/settings/models", () => HttpResponse.json(metaFixture.effective_settings)),
      http.get("/api/metrics", ({ request: req }) => {
        requestedUrls.push(req.url);
        return HttpResponse.json(metricsFixture);
      }),
      http.get("/api/tasks", ({ request: req }) => {
        requestedUrls.push(req.url);
        return HttpResponse.json(tasksFixture);
      }),
      http.get("/api/tasks/:id", () => HttpResponse.json(taskAdrFixture)),
      http.get("/api/tasks/:id/diff", () => HttpResponse.json({ task_id: "t1", source: "artifact_store", diff: "" })),
      http.post("/api/tasks/:id/approve", () => HttpResponse.json(taskAdrFixture)),
      http.post("/api/tasks/:id/decide", () => HttpResponse.json(taskAdrFixture)),
      http.post("/api/tasks/:id/feedback", () => HttpResponse.json(taskAdrFixture)),
      http.post("/api/tasks/:id/cancel", () => HttpResponse.json(taskAdrFixture)),
      http.post("/api/tasks/:id/ask", () =>
        HttpResponse.json({
          task_id: "t1",
          answer: "ok",
          input_tokens: 1,
          output_tokens: 1,
          cached_tokens: 0,
          cost_usd: 0,
          runner: "agy",
          model: "fast",
        }),
      ),
      http.get("/api/tasks/:id/artifacts", () => HttpResponse.json({ task_id: "t1", artifacts: [] })),
      http.get("/api/discovery/sessions", ({ request: req }) => {
        requestedUrls.push(req.url);
        return HttpResponse.json({ sessions: [] });
      }),
      http.post("/api/discovery/sessions", () => HttpResponse.json({ session: {}, reply: "hi" }, { status: 201 })),
      http.get("/api/discovery/sessions/:id", () => HttpResponse.json({ session: {} })),
      http.post("/api/discovery/sessions/:id/messages", () => HttpResponse.json({ session: {}, reply: "ok" })),
      http.post("/api/discovery/sessions/:id/confirm", () => HttpResponse.json({ session: {}, task: {} })),
      http.post("/api/discovery/sessions/:id/discard", () => HttpResponse.json({ session: {} })),
      http.post("/api/discovery/sessions/:id/save-backlog", () => HttpResponse.json({ item: {}, session: {} })),
      http.post("/api/discovery/sessions/:id/apply-split", () => HttpResponse.json({ phase: {}, items: [], session: {} })),
      http.get("/api/backlog", ({ request: req }) => {
        requestedUrls.push(req.url);
        return HttpResponse.json({ items: [] });
      }),
      http.post("/api/backlog", () => HttpResponse.json({ item: {}, children: [] }, { status: 201 })),
      http.get("/api/backlog/:id", () => HttpResponse.json({ item: {}, children: [] })),
      http.patch("/api/backlog/:id", () => HttpResponse.json({ item: {}, children: [] })),
      http.delete("/api/backlog/:id", () => HttpResponse.json({ item_id: "bl-1", deleted_count: 1 })),
      http.post("/api/backlog/:id/discuss", () => HttpResponse.json({ item: {}, session: {}, reply: "ok" })),
      http.post("/api/backlog/:id/launch", () => HttpResponse.json({ item: {}, task: {} })),
      http.post("/api/backlog/import", () =>
        HttpResponse.json({ repo_alias: "alpha", file_path: "docs/brain/backlog.md", scanned: 2, created: 2, skipped_existing: 0, items: [] }),
      ),
    );

    await getMe();
    await logout();
    await getMeta();
    await patchModelSettings({ active_preset: "balanced" });
    await getMetrics({ repo: "alpha", workflow: "sdd" });
    await listTasks({ status: "RUNNING", repo: "alpha", limit: 25 });
    await getTask("task 1");
    await getTaskDiff("task-1");
    await approveTask("task-1", "ok");
    await decideTask("task-1", 2);
    await feedbackTask("task-1", { message: "fix", target_stage: "build" });
    await cancelTask("task-1", "stop");
    await askTask("task-1", "why?");
    await listTaskArtifacts("task-1");
    await listDiscoverySessions({ status: "ACTIVE", limit: 10 });
    await createDiscoverySession({ repo_alias: "alpha", initial_idea: "idea" });
    await getDiscoverySession("disc-1");
    await postDiscoveryMessage("disc-1", "msg");
    await confirmDiscoverySession("disc-1", { pause_after_spec: true });
    await discardDiscoverySession("disc-1");
    await saveDiscoveryToBacklog("disc-1", { title: "Saved item" });
    await applyDiscoverySplit("disc-1", { phase_item_id: "bl-phase-1" });
    await listBacklogItems({ repo: "alpha", status: "OPEN", kind: "feature", include_archived: true });
    await createBacklogItem({ repo_alias: "alpha", title: "New item" });
    await getBacklogItem("bl-1");
    await updateBacklogItem("bl-1", { priority: "P1" });
    await deleteBacklogItem("bl-1");
    await discussBacklogItem("bl-1", { chat_id: 0 });
    await launchBacklogItem("bl-1", { workflow_name: "odd", depends_on_task_id: "task-0" });
    await importBacklogMarkdown({ repo_alias: "alpha" });

    expect(requestedUrls.some((u) => u.includes("/api/metrics?repo=alpha&workflow=sdd"))).toBe(true);
    expect(requestedUrls.some((u) => u.includes("/api/tasks?status=RUNNING&repo=alpha&limit=25"))).toBe(true);
    expect(requestedUrls.some((u) => u.includes("/api/discovery/sessions?status=ACTIVE&limit=10"))).toBe(true);
    expect(
      requestedUrls.some((u) =>
        u.includes("/api/backlog?repo=alpha&status=OPEN&kind=feature&include_archived=true"),
      ),
    ).toBe(true);
    expect(artifactUrl("task/1", "screens/shot #1.png")).toBe("/api/tasks/task%2F1/artifacts/screens/shot%20%231.png");
  });
});

describe("api/queryClient", () => {
  it("clears cache and calls onUnauthorized when a query or mutation fails with 401", async () => {
    const onUnauthorized = vi.fn();
    const queryClient: QueryClient = createAppQueryClient({ onUnauthorized });
    queryClient.setQueryData(queryKeys.meta, metaFixture);

    server.use(
      http.get("/api/tasks", () => HttpResponse.json({ detail: "Authentication required." }, { status: 401 })),
    );

    await expect(
      queryClient.fetchQuery({
        queryKey: queryKeys.tasks(),
        queryFn: () => listTasks(),
      }),
    ).rejects.toBeInstanceOf(ApiError);

    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    expect(queryClient.getQueryData(queryKeys.meta)).toBeUndefined();
  });

  it("retries up to 2 times only for 5xx/network errors and never for 4xx", async () => {
    const onUnauthorized = vi.fn();
    const queryClient = createAppQueryClient({ onUnauthorized });
    let calls500 = 0;
    let calls404 = 0;

    server.use(
      http.get("/api/meta", () => {
        calls500 += 1;
        return HttpResponse.json({ detail: "Boom" }, { status: 500 });
      }),
      http.get("/api/tasks/missing", () => {
        calls404 += 1;
        return HttpResponse.json({ detail: "Not found" }, { status: 404 });
      }),
    );

    await expect(
      queryClient.fetchQuery({
        queryKey: queryKeys.meta,
        queryFn: () => getMeta(),
        retryDelay: 0,
      }),
    ).rejects.toBeInstanceOf(ApiError);
    expect(calls500).toBe(3);

    await expect(
      queryClient.fetchQuery({
        queryKey: queryKeys.task("missing"),
        queryFn: () => getTask("missing"),
        retryDelay: 0,
      }),
    ).rejects.toBeInstanceOf(ApiError);
    expect(calls404).toBe(1);
    expect(onUnauthorized).not.toHaveBeenCalled();
  });
});
