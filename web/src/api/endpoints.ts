import { request } from "./client";
import type {
  AuthMeResponse,
  CreateDiscoveryBody,
  CreateTaskBody,
  DiscoveryConfirmBody,
  DiscoveryConfirmResponse,
  DiscoveryReplyResponse,
  DiscoverySessionFilters,
  DiscoverySessionListResponse,
  DiscoverySessionResponse,
  EffectiveModelSettings,
  FeedbackBody,
  LogoutResponse,
  MetaResponse,
  MetricsFilters,
  MetricsResponse,
  PatchModelSettingsBody,
  TaskArtifactsResponse,
  TaskDetailResponse,
  TaskDiffResponse,
  TaskListFilters,
  TaskListResponse,
  TaskQuestionAnswer,
} from "./types";

function jsonInit(method: "POST" | "PATCH", body: unknown): RequestInit {
  return {
    method,
    body: JSON.stringify(body),
  };
}

function buildQuery(params: Record<string, string | number | undefined>): string {
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") {
      sp.set(key, String(value));
    }
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

export function getMe(): Promise<AuthMeResponse> {
  return request<AuthMeResponse>("/auth/me");
}

export function login(token: string): Promise<AuthMeResponse> {
  return request<AuthMeResponse>("/auth/login", jsonInit("POST", { token }));
}

export function logout(): Promise<LogoutResponse> {
  return request<LogoutResponse>("/auth/logout", { method: "POST" });
}

export function getMeta(): Promise<MetaResponse> {
  return request<MetaResponse>("/meta");
}

export function patchModelSettings(body: PatchModelSettingsBody): Promise<EffectiveModelSettings> {
  return request<EffectiveModelSettings>("/settings/models", jsonInit("PATCH", body));
}

export function getMetrics(filters?: MetricsFilters): Promise<MetricsResponse> {
  const qs = buildQuery({ repo: filters?.repo, workflow: filters?.workflow });
  return request<MetricsResponse>(`/metrics${qs}`);
}

export function listTasks(filters?: TaskListFilters): Promise<TaskListResponse> {
  const qs = buildQuery({
    status: filters?.status,
    repo: filters?.repo,
    limit: filters?.limit,
  });
  return request<TaskListResponse>(`/tasks${qs}`);
}

export function createTask(body: CreateTaskBody): Promise<TaskDetailResponse> {
  return request<TaskDetailResponse>("/tasks", jsonInit("POST", body));
}

export function getTask(taskId: string): Promise<TaskDetailResponse> {
  return request<TaskDetailResponse>(`/tasks/${encodeURIComponent(taskId)}`);
}

export function getTaskDiff(taskId: string): Promise<TaskDiffResponse> {
  return request<TaskDiffResponse>(`/tasks/${encodeURIComponent(taskId)}/diff`);
}

export function approveTask(taskId: string, note?: string): Promise<TaskDetailResponse> {
  return request<TaskDetailResponse>(
    `/tasks/${encodeURIComponent(taskId)}/approve`,
    jsonInit("POST", note ? { note } : {}),
  );
}

export function decideTask(taskId: string, option: number): Promise<TaskDetailResponse> {
  return request<TaskDetailResponse>(
    `/tasks/${encodeURIComponent(taskId)}/decide`,
    jsonInit("POST", { option }),
  );
}

export function feedbackTask(taskId: string, body: FeedbackBody): Promise<TaskDetailResponse> {
  return request<TaskDetailResponse>(
    `/tasks/${encodeURIComponent(taskId)}/feedback`,
    jsonInit("POST", body),
  );
}

export function cancelTask(taskId: string, reason?: string): Promise<TaskDetailResponse> {
  return request<TaskDetailResponse>(
    `/tasks/${encodeURIComponent(taskId)}/cancel`,
    jsonInit("POST", reason ? { reason } : {}),
  );
}

export function askTask(taskId: string, question: string): Promise<TaskQuestionAnswer> {
  return request<TaskQuestionAnswer>(
    `/tasks/${encodeURIComponent(taskId)}/ask`,
    jsonInit("POST", { question }),
  );
}

export function listTaskArtifacts(taskId: string): Promise<TaskArtifactsResponse> {
  return request<TaskArtifactsResponse>(`/tasks/${encodeURIComponent(taskId)}/artifacts`);
}

export function artifactUrl(taskId: string, artifactPath: string): string {
  const encodedPath = artifactPath
    .split("/")
    .filter((segment) => segment.length > 0)
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  return `/api/tasks/${encodeURIComponent(taskId)}/artifacts/${encodedPath}`;
}

export function listDiscoverySessions(filters?: DiscoverySessionFilters): Promise<DiscoverySessionListResponse> {
  const qs = buildQuery({
    status: filters?.status,
    limit: filters?.limit,
  });
  return request<DiscoverySessionListResponse>(`/discovery/sessions${qs}`);
}

export function createDiscoverySession(body: CreateDiscoveryBody): Promise<DiscoveryReplyResponse> {
  return request<DiscoveryReplyResponse>("/discovery/sessions", jsonInit("POST", body));
}

export function getDiscoverySession(sessionId: string): Promise<DiscoverySessionResponse> {
  return request<DiscoverySessionResponse>(`/discovery/sessions/${encodeURIComponent(sessionId)}`);
}

export function postDiscoveryMessage(sessionId: string, message: string): Promise<DiscoveryReplyResponse> {
  return request<DiscoveryReplyResponse>(
    `/discovery/sessions/${encodeURIComponent(sessionId)}/messages`,
    jsonInit("POST", { message }),
  );
}

export function confirmDiscoverySession(
  sessionId: string,
  body: DiscoveryConfirmBody,
): Promise<DiscoveryConfirmResponse> {
  return request<DiscoveryConfirmResponse>(
    `/discovery/sessions/${encodeURIComponent(sessionId)}/confirm`,
    jsonInit("POST", body),
  );
}

export function discardDiscoverySession(sessionId: string): Promise<DiscoverySessionResponse> {
  return request<DiscoverySessionResponse>(
    `/discovery/sessions/${encodeURIComponent(sessionId)}/discard`,
    { method: "POST" },
  );
}
