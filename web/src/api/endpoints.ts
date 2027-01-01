import { request } from "./client";
import type {
  ApplyDiscoverySplitBody,
  ApplyDiscoverySplitResponse,
  AuthMeResponse,
  BacklogDetailResponse,
  Bot,
  BotGrant,
  BotListResponse,
  BotProposal,
  CreatedBot,
  BacklogListFilters,
  BacklogListResponse,
  CreateBacklogItemBody,
  CreateDiscoveryBody,
  CreateTaskBody,
  DeleteBacklogItemResponse,
  ContractPreview,
  ContinueTaskBody,
  ContractSource,
  ContractTerms,
  DiscoveryConfirmBody,
  DiscoveryConfirmResponse,
  DiscoveryReplyResponse,
  DiscoverySessionFilters,
  DiscoverySessionListResponse,
  DiscoverySessionResponse,
  DiscussBacklogBody,
  DiscussBacklogResponse,
  EffectiveModelSettings,
  FeedbackBody,
  ImportBacklogBody,
  ImportBacklogResponse,
  LaunchBacklogBody,
  LaunchBacklogResponse,
  LogoutResponse,
  MetaResponse,
  MetricsFilters,
  MetricsResponse,
  ParkTaskBody,
  PatchBudgetSettingsBody,
  PatchModelSettingsBody,
  ResolveTaskBody,
  RetryTaskBody,
  SaveDiscoveryToBacklogBody,
  SaveDiscoveryToBacklogResponse,
  TaskArtifactsResponse,
  TaskDetailResponse,
  TaskDiffResponse,
  TaskListFilters,
  TaskListResponse,
  StepRunOutputResponse,
  TaskQuestionAnswer,
  TaskRetryDiagnostics,
  UpdateBacklogItemBody,
  BudgetSettings,
} from "./types";

function jsonInit(method: "POST" | "PATCH", body: unknown): RequestInit {
  return {
    method,
    body: JSON.stringify(body),
  };
}

function buildQuery(params: Record<string, string | number | boolean | undefined>): string {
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

export function patchBudgetSettings(body: PatchBudgetSettingsBody): Promise<BudgetSettings> {
  return request<BudgetSettings>("/settings/budget", jsonInit("PATCH", body));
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

export function getStepRunOutput(
  taskId: string,
  stepId: number,
): Promise<StepRunOutputResponse> {
  return request<StepRunOutputResponse>(
    `/tasks/${encodeURIComponent(taskId)}/steps/${stepId}/output`,
  );
}

export function approveTask(
  taskId: string,
  note?: string,
  merge?: boolean,
  expectedRevision?: string,
  expectedPrUrl?: string,
): Promise<TaskDetailResponse> {
  const payload: {
    note?: string;
    merge?: boolean;
    expected_revision?: string;
    expected_pr_url?: string;
  } = {};
  if (note) payload.note = note;
  if (merge !== undefined) payload.merge = merge;
  if (expectedRevision) payload.expected_revision = expectedRevision;
  if (expectedPrUrl) payload.expected_pr_url = expectedPrUrl;
  return request<TaskDetailResponse>(
    `/tasks/${encodeURIComponent(taskId)}/approve`,
    jsonInit("POST", payload),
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

export function getTaskRetryPlan(taskId: string): Promise<TaskRetryDiagnostics> {
  return request<TaskRetryDiagnostics>(`/tasks/${encodeURIComponent(taskId)}/retry-plan`);
}

export function retryTask(taskId: string, body: RetryTaskBody): Promise<TaskDetailResponse> {
  return request<TaskDetailResponse>(
    `/tasks/${encodeURIComponent(taskId)}/retry`,
    jsonInit("POST", body),
  );
}

export function continueTask(
  taskId: string,
  body: ContinueTaskBody = {},
): Promise<TaskDetailResponse> {
  return request<TaskDetailResponse>(
    `/tasks/${encodeURIComponent(taskId)}/continue`,
    jsonInit("POST", body),
  );
}

export function parkTask(taskId: string, body?: ParkTaskBody): Promise<TaskDetailResponse> {
  return request<TaskDetailResponse>(
    `/tasks/${encodeURIComponent(taskId)}/park`,
    jsonInit("POST", body ?? {}),
  );
}

export function resolveTask(taskId: string, body: ResolveTaskBody): Promise<TaskDetailResponse> {
  return request<TaskDetailResponse>(
    `/tasks/${encodeURIComponent(taskId)}/resolve`,
    jsonInit("POST", body),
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

export function artifactUrl(taskId: string, artifactPath: string, sha256?: string | null): string {
  const encodedPath = artifactPath
    .split("/")
    .filter((segment) => segment.length > 0)
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  const path = `/api/tasks/${encodeURIComponent(taskId)}/artifacts/${encodedPath}`;
  return sha256 ? `${path}?v=${encodeURIComponent(sha256)}` : path;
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

export function saveDiscoveryToBacklog(
  sessionId: string,
  body?: SaveDiscoveryToBacklogBody,
): Promise<SaveDiscoveryToBacklogResponse> {
  return request<SaveDiscoveryToBacklogResponse>(
    `/discovery/sessions/${encodeURIComponent(sessionId)}/save-backlog`,
    jsonInit("POST", body ?? {}),
  );
}

export function applyDiscoverySplit(
  sessionId: string,
  body?: ApplyDiscoverySplitBody,
): Promise<ApplyDiscoverySplitResponse> {
  return request<ApplyDiscoverySplitResponse>(
    `/discovery/sessions/${encodeURIComponent(sessionId)}/apply-split`,
    jsonInit("POST", body ?? {}),
  );
}

export function listBacklogItems(filters?: BacklogListFilters): Promise<BacklogListResponse> {
  const qs = buildQuery({
    repo: filters?.repo,
    status: filters?.status,
    kind: filters?.kind,
    include_archived: filters?.include_archived ? "true" : undefined,
  });
  return request<BacklogListResponse>(`/backlog${qs}`);
}

export function createBacklogItem(body: CreateBacklogItemBody): Promise<BacklogDetailResponse> {
  return request<BacklogDetailResponse>("/backlog", jsonInit("POST", body));
}

export function getBacklogItem(itemId: string): Promise<BacklogDetailResponse> {
  return request<BacklogDetailResponse>(`/backlog/${encodeURIComponent(itemId)}`);
}

export function updateBacklogItem(
  itemId: string,
  body: UpdateBacklogItemBody,
): Promise<BacklogDetailResponse> {
  return request<BacklogDetailResponse>(
    `/backlog/${encodeURIComponent(itemId)}`,
    jsonInit("PATCH", body),
  );
}

export function deleteBacklogItem(itemId: string): Promise<DeleteBacklogItemResponse> {
  return request<DeleteBacklogItemResponse>(`/backlog/${encodeURIComponent(itemId)}`, {
    method: "DELETE",
  });
}

export function discussBacklogItem(
  itemId: string,
  body?: DiscussBacklogBody,
): Promise<DiscussBacklogResponse> {
  return request<DiscussBacklogResponse>(
    `/backlog/${encodeURIComponent(itemId)}/discuss`,
    jsonInit("POST", body ?? {}),
  );
}

export function previewContract(
  body: ContractSource & { terms?: ContractTerms },
): Promise<ContractPreview> {
  return request<ContractPreview>("/contracts/preview", jsonInit("POST", body));
}

export function launchBacklogItem(
  itemId: string,
  body?: LaunchBacklogBody,
): Promise<LaunchBacklogResponse> {
  return request<LaunchBacklogResponse>(
    `/backlog/${encodeURIComponent(itemId)}/launch`,
    jsonInit("POST", body ?? {}),
  );
}

export function importBacklogMarkdown(body: ImportBacklogBody): Promise<ImportBacklogResponse> {
  return request<ImportBacklogResponse>("/backlog/import", jsonInit("POST", body));
}

export function listBots(): Promise<BotListResponse> {
  return request<BotListResponse>("/bots");
}

export function createBot(body: { name: string; grants: BotGrant[] }): Promise<CreatedBot> {
  return request<CreatedBot>("/bots", jsonInit("POST", body));
}

export function updateBot(
  botId: string,
  body: { name?: string; grants?: BotGrant[] },
): Promise<{ bot: Bot }> {
  return request<{ bot: Bot }>(`/bots/${encodeURIComponent(botId)}`, jsonInit("PATCH", body));
}

export function revokeBot(botId: string): Promise<{ revoked: boolean }> {
  return request<{ revoked: boolean }>(`/bots/${encodeURIComponent(botId)}`, { method: "DELETE" });
}

export function listBotProposals(): Promise<{ proposals: BotProposal[] }> {
  return request<{ proposals: BotProposal[] }>("/bot-proposals");
}

export function settleBotProposal(proposalId: string, how: "accept" | "discard"): Promise<unknown> {
  return request<unknown>(`/bot-proposals/${encodeURIComponent(proposalId)}/${how}`, { method: "POST" });
}
