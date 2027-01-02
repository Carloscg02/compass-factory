import type { TaskStatus } from "@/domain/status";

export interface AuthMeResponse {
  authenticated: boolean;
  mode: string;
}

export interface LogoutResponse {
  authenticated: boolean;
}

export interface HealthResponse {
  status: string;
}

export interface RepoEntry {
  alias: string;
  path: string;
}

export interface WorkflowStageConfig {
  id: string;
  kind: string;
  enabled: boolean;
  role: string | null;
  skills: string[];
  commands: string[];
  read_only: boolean;
  on_failure_goto: string | null;
  on_escalate_goto: string | null;
  max_retries: number;
  require_approval: boolean;
  prompt_instructions: string | null;
  decision_gate: boolean;
  inject_context_brief: boolean;
  audit_verdict: boolean | null;
  risk_tiered_review: boolean;
  handoff_output: boolean;
  require_compass_brain?: boolean;
  refuter_role?: string | null;
}

export interface WorkflowProfile {
  name: string;
  description: string;
  source: string;
  stages?: WorkflowStageConfig[];
}

export interface RoleRouting {
  runner: string;
  model: string;
}

export interface EffectiveRoleSetting {
  runner: string;
  model: string;
  source: string;
}

export interface ModelPreset {
  name: string;
  description: string;
  roles: Record<string, RoleRouting>;
}

export interface EffectiveModelSettings {
  active_preset: string | null;
  roles: Record<string, EffectiveRoleSetting>;
}

export interface RepositoryWorkflows {
  workflows: WorkflowProfile[];
  legacy_workflows?: Record<string, WorkflowProfile>;
  default_workflow: string;
}

export interface BudgetSettings {
  max_order_calls: number;
  default_max_order_calls: number;
}

export interface MetaResponse extends RepositoryWorkflows {
  repos: RepoEntry[];
  repo_workflows?: Record<string, RepositoryWorkflows>;
  presets: Record<string, ModelPreset>;
  model_catalog: Record<string, string[]>;
  registered_runners: string[];
  effective_settings: EffectiveModelSettings;
  budget?: BudgetSettings;
}

export interface PatchBudgetSettingsBody {
  max_order_calls: number;
}

export interface PatchModelSettingsBody {
  active_preset?: string | null;
  clear_preset?: boolean;
  role_overrides?: Record<string, RoleRouting | null> | null;
  reset_role_overrides?: boolean;
}

export interface WorkflowMetricsSummary {
  workflow_name: string;
  total_tasks: number;
  completed_tasks: number;
  failed_tasks: number;
  cancelled_tasks: number;
  active_tasks: number;
  success_rate: number;
  total_cost_usd: number;
  avg_cost_usd: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cached_tokens: number;
  avg_duration_sec: number;
  avg_step_runs: number;
}

export interface MetricsResponse {
  metrics: WorkflowMetricsSummary[];
}

export interface MetricsFilters {
  repo?: string;
  workflow?: string;
}

export interface PendingDecision {
  summary: string;
  affected_adrs: string[];
  options: string[];
  raw_block: string;
}

export interface CheckEvidenceItem {
  command: string;
  passed: boolean;
  exit_code: number;
  duration_sec: number;
  error_excerpt: string | null;
}

export interface TamperingReport {
  flagged: boolean;
  deleted_test_files: string[];
  modified_test_files: string[];
  added_skip_markers: string[];
  modified_check_configs: string[];
  added_suppressions?: string[];
  reasons: string[];
}

export interface ArtifactItem {
  sha256?: string | null;
  attempt?: number | null;
  stage_id?: string | null;
  build_digest?: string | null;
  diagnostic?: boolean;
  path: string;
  kind: string;
  mime_type: string | null;
  size_bytes: number | null;
  url?: string;
}

export type AcceptanceStatus = "pass" | "fail" | "error";

export interface AcceptanceEvidence {
  mode: "shadow" | "enforce";
  status: AcceptanceStatus;
  fingerprint: string;
  candidate: string;
  results: {
    id: string;
    criterion: string;
    status: AcceptanceStatus;
    duration_sec: number;
    reason: string;
  }[];
}

export type BaseRedStatus = "fail_then_pass" | "pass_then_pass" | "inconclusive" | "skipped";

export interface BaseRedEvidence {
  mode: string;
  status: BaseRedStatus;
  base_ref: string;
  test_files: string[];
  command: string;
  base_exit_code: number | null;
  candidate_passed: boolean | null;
  duration_sec: number;
  reason: string;
  error_excerpt: string | null;
}

export interface MergeGovernanceReceipt {
  classification: string;
  requires_human_merge_approval: boolean;
  target_repo_identity: string;
  candidate_head_sha: string | null;
  candidate_digest: string | null;
  pr_url: string | null;
  triggered_reasons: string[];
  identity_verified: boolean;
  approved_by: string | null;
  decision: string | null;
  recorded_at: string;
}

export interface VerificationEvidence {
  captured_labels?: string[];
  missing_captures?: string[];
  candidate_digest?: string | null;
  attempt?: number | null;
  evidence_stale?: boolean;
  stage_id: string;
  checks: CheckEvidenceItem[];
  all_checks_passed: boolean;
  /** Absent in receipts served by earlier versions. */
  check_outcome?: "pending" | "absent" | "failed" | "passed";
  tampering: TamperingReport;
  risk_level: string | null;
  triggered_risk_rules: string[];
  exception_summary: string | null;
  artifacts: ArtifactItem[];
  recorded_at: string;
  acceptance?: AcceptanceEvidence | null;
  base_red?: BaseRedEvidence | null;
  merge_governance?: MergeGovernanceReceipt | null;
}

export interface TaskRecord {
  task_id: string;
  repo_path: string;
  title: string;
  status: TaskStatus;
  current_stage: string;
  paused_from_stage: string | null;
  retry_after: string | null;
  worktree_path: string | null;
  branch_name: string | null;
  error: string | null;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cached_tokens: number;
  total_cost_usd: number;
  created_at: string;
  updated_at: string;
  pr_url: string | null;
  context_brief: string | null;
  pause_after_spec: boolean;
  enable_refuter?: boolean;
  pending_decision_json: string | null;
  depends_on_task_id: string | null;
  workflow_name: string;
  model_preset: string | null;
  role_overrides_json: string | null;
  verification_evidence_json: string | null;
  source_issue_number: number | null;
  source_issue_url: string | null;
  base_ref?: string | null;
  parked_at?: string | null;
  parked_reason?: string | null;
  retry_state_json?: string | null;
  verification_evidence: VerificationEvidence | null;
  pending_decision: PendingDecision | null;
}

export type FailureCause =
  | "delivery"
  | "git_sync"
  | "audit"
  | "check"
  | "agent"
  | "dependency"
  | "unknown";

export interface RetryStageOption {
  stage_id: string;
  label: string;
  description: string;
  recommended: boolean;
  delivery_only: boolean;
  clean_audit: boolean;
}

export interface DeliveryEffectsSummary {
  has_commit: boolean;
  has_remote_branch: boolean;
  pr_url: string | null;
  pr_state: string | null;
  pending_delivery: boolean;
}

export interface WorktreeIntegrityStatus {
  worktree_exists: boolean;
  branch_exists: boolean;
  branch_matches: boolean;
  repo_matches: boolean;
  has_merge_conflict: boolean;
  base_ref_resolvable: boolean;
  workflow_available: boolean;
  issues: string[];
  recovery_options: string[];
  current_branch: string | null;
  base_ref: string | null;
}

export interface RecoverableChangesSummary {
  worktree_path: string | null;
  branch_name: string | null;
  changed_files: string[];
  untracked_files: string[];
  added_lines: number;
  deleted_lines: number;
  has_uncommitted_changes: boolean;
  spec_files: string[];
  has_spec_artifacts: boolean;
  pr_url: string | null;
}

export interface ReviewPause {
  id: number;
  kind?: "review" | "call_budget";
  stage: string;
  reasons: string[];
  explanation: string;
  rejections: number;
  limit: number;
  revision: string;
  calls_left: number | null;
  calls_used?: number | null;
  calls_limit?: number | null;
  calls_remaining?: number | null;
  audit_step: number | null;
  detail: string | null;
  max_corrections: number;
  options: { id: string; label: string; description: string }[];
}

export interface TaskRetryDiagnostics {
  task_id: string;
  task_status: TaskStatus;
  failed_stage: string;
  failure_reason: string;
  failure_cause: FailureCause;
  previous_attempts: Record<string, number>;
  total_attempts: number;
  total_cost_usd: number;
  total_tokens: number;
  evidence_summary: string;
  evidence_stale: boolean;
  checks_passed: boolean | null;
  artifact_paths: string[];
  recoverable_changes: RecoverableChangesSummary;
  delivery_effects: DeliveryEffectsSummary;
  integrity: WorktreeIntegrityStatus;
  recommended_stage: string | null;
  recommended_reason: string;
  target_options: RetryStageOption[];
  dependency_met: boolean;
  dependency_error: string | null;
  can_retry: boolean;
  parked: boolean;
  parked_at: string | null;
  parked_reason: string | null;
  current_role_overrides: Record<string, RoleRouting>;
  retry_history: Record<string, unknown>[];
  pause?: ReviewPause | null;
  workflow_name?: string | null;
  enable_refuter?: boolean;
}

export interface RetryTaskBody {
  target_stage?: string | null;
  note?: string | null;
  role_overrides?: Record<string, RoleRouting> | null;
  requested_by?: string | null;
  worktree_recovery?: string | null;
  pause_id?: number | null;
  max_corrections?: number | null;
}

export interface ContinueTaskBody {
  note?: string | null;
  requested_by?: string | null;
}

export interface ParkTaskBody {
  reason?: string | null;
  requested_by?: string | null;
}

export interface ResolveTaskBody {
  commit_ref: string;
  note?: string | null;
  pr_url?: string | null;
  prune_worktree?: boolean;
  requested_by?: string | null;
}

export interface StepRunRecord {
  id: number;
  task_id: string;
  stage_id: string;
  role: string | null;
  runner: string | null;
  model: string | null;
  attempt: number;
  exit_code: number;
  status: string;
  duration_sec: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  cost_usd: number;
  summary: string | null;
  error: string | null;
  created_at: string;
  handoff_text?: string | null;
  has_full_output?: boolean;
  output_char_count?: number | null;
  summary_truncated?: boolean;
  failure_cause?: "infrastructure" | "checks" | null;
}

export interface StepRunOutputResponse {
  step_id: number;
  stage_id: string;
  output: string;
  char_count: number;
}

export interface ExplainedRiskRule {
  code: string;
  label: string;
  explanation: string;
}

export interface ChecksSummary {
  total: number;
  passed_count: number;
  failed_count: number;
  passed_commands: string[];
  failed_commands: string[];
  summary: string;
}

export type TamperingAuditStatus =
  | "approved"
  | "changes_requested"
  | "escalated"
  | "unavailable";

export interface TamperingAuditVerdict {
  status: TamperingAuditStatus;
  label: string;
  detail: string;
  stage_id: string | null;
  attempt: number | null;
  recorded_at: string | null;
}

export interface ApprovalSummary {
  change_summary: string;
  change_summary_missing: boolean;
  risk_level: string | null;
  risk_label: string;
  risk_rules: ExplainedRiskRule[];
  checks: ChecksSummary;
  tampering_flagged: boolean;
  tampering_audit: TamperingAuditVerdict | null;
}

export interface CallBudget {
  used: number;
  limit: number;
  remaining: number;
  /** Legacy alias kept for API compatibility. */
  order_remaining?: number;
  uncertain: number;
  reason: string | null;
  resume: string;
}

export interface CriterionEvidenceItem {
  checked_digest: string | null;
  criterion_id: string;
  criterion: string;
  state: string;
  detail: string;
  test: string | null;
  scenario_id: string | null;
  projects: [string, string][];
  pending_coverage: string;
  vehicle_raw: string;
  essential: boolean;
}

export interface CriterionEvidence {
  rejected_ids?: string[];
  attempt: number | null;
  candidate_digest: string | null;
  pending_coverage: string[];
  validation_issues: string[];
  items: CriterionEvidenceItem[];
}

export interface TaskDetailResponse {
  call_budget?: CallBudget | null;
  backlog_item_id?: string | null;
  criterion_evidence?: CriterionEvidence | null;
  evidence_stale?: boolean;
  /** Difference between the frozen order and its item today. */
  order_change?: string | null;
  task: TaskRecord;
  step_runs: StepRunRecord[];
  verification_evidence: VerificationEvidence | null;
  pending_decision: PendingDecision | null;
  artifacts: ArtifactItem[];
  retry_diagnostics?: TaskRetryDiagnostics | null;
  approval_summary?: ApprovalSummary | null;
  merge_governance?: MergeGovernanceReceipt | null;
}

export interface TaskListResponse {
  tasks: TaskRecord[];
}

export interface TaskListFilters {
  status?: TaskStatus | "";
  repo?: string;
  limit?: number;
}

export interface CreateTaskBody {
  repo_alias: string;
  title: string;
  workflow_name?: string | null;
  model_preset?: string | null;
  role_overrides?: Record<string, RoleRouting> | null;
  pause_after_spec?: boolean;
  enable_refuter?: boolean;
  depends_on_task_id?: string | null;
  context_brief?: string | null;
}

export interface FeedbackBody {
  message: string;
  target_stage?: string | null;
}

export interface TaskQuestionAnswer {
  task_id: string;
  answer: string;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  cost_usd: number;
  runner: string;
  model: string;
}

export interface TaskDiffResponse {
  task_id: string;
  source: string;
  diff: string;
}

export interface TaskArtifactsResponse {
  task_id: string;
  artifacts: ArtifactItem[];
}

export type DiscoveryStatus = "ACTIVE" | "CONFIRMED" | "DISCARDED";

export type BacklogItemKind = "feature" | "phase";

export type BacklogItemStatus = "OPEN" | "IN_DISCOVERY" | "QUEUED" | "DONE" | "ARCHIVED";

export type BacklogPriority = "P0" | "P1" | "P2" | "P3";

export interface BacklogSplitProposal {
  /** Ids of the criteria of the order that this part keeps. */
  criteria?: string[];
  allowed?: string[];
  title: string;
  summary: string;
  details_md: string;
  priority: BacklogPriority;
}

export interface DiscoveryTurn {
  role: string;
  content: string;
  created_at: string;
}

export interface DiscoverySessionRecord {
  session_id: string;
  chat_id: number;
  repo_alias: string;
  repo_path: string;
  initial_idea: string;
  status: DiscoveryStatus;
  turns: DiscoveryTurn[];
  latest_brief: string | null;
  has_contract_draft?: boolean;
  created_task_id: string | null;
  backlog_item_id: string | null;
  backlog_item_kind?: BacklogItemKind | null;
  latest_split: BacklogSplitProposal[];
  total_input_tokens: number;
  total_output_tokens: number;
  total_cached_tokens: number;
  total_cost_usd: number;
  created_at: string;
  updated_at: string;
}

export interface DiscoverySessionListResponse {
  sessions: DiscoverySessionRecord[];
}

export interface DiscoverySessionFilters {
  status?: DiscoveryStatus | "";
  limit?: number;
}

export interface CreateDiscoveryBody {
  repo_alias: string;
  initial_idea: string;
  chat_id?: number;
}

export interface DiscoverySessionResponse {
  session: DiscoverySessionRecord;
}

export interface DiscoveryReplyResponse {
  session: DiscoverySessionRecord;
  reply: string;
}

export interface DiscoveryConfirmBody {
  contract?: ContractSubmission;
  pause_after_spec?: boolean;
  enable_refuter?: boolean;
  workflow_name?: string | null;
  model_preset?: string | null;
  role_overrides?: Record<string, RoleRouting> | null;
}

export interface DiscoveryConfirmResponse {
  session: DiscoverySessionRecord;
  task: TaskRecord;
}

export interface BacklogItem {
  item_id: string;
  repo_alias: string;
  repo_path: string;
  parent_id: string | null;
  kind: BacklogItemKind;
  title: string;
  summary: string;
  details_md: string;
  priority: BacklogPriority;
  status: BacklogItemStatus;
  position: number;
  discovery_session_id: string | null;
  task_id: string | null;
  source_key: string | null;
  created_at: string;
  updated_at: string;
  task_status: TaskStatus | null;
  discovery_status: DiscoveryStatus | null;
  /** Fingerprint of its text and priority. */
  content_rev?: string;
}

export interface BacklogListFilters {
  repo?: string;
  status?: BacklogItemStatus | "";
  kind?: BacklogItemKind | "";
  include_archived?: boolean;
}

export interface BacklogListResponse {
  items: BacklogItem[];
}

export interface BacklogDetailResponse {
  item: BacklogItem;
  children: BacklogItem[];
  linked_task_diagnostics?: TaskRetryDiagnostics | null;
}

export interface ContractCriterion {
  id: string;
  texto: string;
  prueba: string;
  objetivo: string;
  esencial: boolean;
}

/** Same closed fields as the `contrato` block of an item. */
export interface ContractTerms {
  version: number;
  resultado: string;
  criterios: ContractCriterion[];
  decisiones: { pregunta: string; respuesta: string }[];
  alcance: { permitir: string[]; prohibir: string[] };
  dependencias: string[];
}

export type ContractSource = { item_id: string } | { session_id: string };

export interface ContractPreview {
  title: string;
  terms: ContractTerms;
  digest: string;
  source_rev: string;
  /** What is missing to confirm it. The factory settles it when planning. */
  gaps: string[];
  /** What cannot be used as written. It is the only thing that prevents launching. */
  errors: string[];
  notes: string[];
  max_calls: number;
  delivery: string;
  automatic_merge: boolean;
}

/** Exactly what was shown. The server rejects it if anything changed. */
export interface ContractSubmission {
  terms: ContractTerms;
  digest: string;
  source_rev: string;
  confirm: boolean;
}

export interface CreateBacklogItemBody {
  repo_alias: string;
  title: string;
  kind?: BacklogItemKind;
  parent_id?: string | null;
  summary?: string;
  details_md?: string;
  priority?: BacklogPriority;
  position?: number;
}

export interface UpdateBacklogItemBody {
  title?: string;
  summary?: string;
  details_md?: string;
  priority?: BacklogPriority;
  status?: BacklogItemStatus;
  kind?: BacklogItemKind;
  parent_id?: string | null;
  position?: number;
}

export interface DeleteBacklogItemResponse {
  item_id: string;
  deleted_count: number;
}

export interface DiscussBacklogBody {
  chat_id?: number;
}

export interface DiscussBacklogResponse {
  item: BacklogItem;
  session: DiscoverySessionRecord;
  reply: string;
}

export interface LaunchBacklogBody {
  contract?: ContractSubmission;
  workflow_name?: string | null;
  model_preset?: string | null;
  role_overrides?: Record<string, RoleRouting> | null;
  pause_after_spec?: boolean;
  enable_refuter?: boolean;
  depends_on_task_id?: string | null;
}

export interface LaunchBacklogResponse {
  item: BacklogItem;
  task: TaskRecord;
}

export interface ImportBacklogBody {
  repo_alias: string;
  file_path?: string | null;
}

export interface BacklogImportConflict {
  item_id: string;
  source_key: string;
  title: string;
  fields: string[];
}

export interface ImportBacklogResponse {
  repo_alias: string;
  file_path: string;
  scanned: number;
  created: number;
  updated?: number;
  skipped_existing: number;
  conflicted?: number;
  conflicts?: BacklogImportConflict[];
  items: BacklogItem[];
}

export interface SaveDiscoveryToBacklogBody {
  title?: string | null;
  summary?: string | null;
  priority?: BacklogPriority;
  kind?: BacklogItemKind;
  parent_id?: string | null;
}

export interface SaveDiscoveryToBacklogResponse {
  item: BacklogItem;
  session: DiscoverySessionRecord;
}

export interface ApplyDiscoverySplitBody {
  phase_item_id?: string | null;
  proposals?: BacklogSplitProposal[] | null;
}

export interface ApplyDiscoverySplitResponse {
  phase: BacklogItem;
  items: BacklogItem[];
  session: DiscoverySessionRecord | null;
}

/** What a connected agent may do in a project. Each one includes the previous ones. */
export type BotLevel = "read" | "propose" | "launch" | "direct";

export interface BotGrant {
  repo_alias: string;
  level: BotLevel;
  daily_proposals: number;
  daily_launches: number;
}

export interface BotCall {
  at: string;
  tool: string;
  repo_alias: string | null;
  outcome: "ok" | "refused" | "error";
}

export interface Bot {
  bot_id: string;
  name: string;
  created_at: string;
  last_used_at: string | null;
  grants: BotGrant[];
  recent_calls: BotCall[];
}

export interface BotListResponse {
  bots: Bot[];
  mcp_path: string;
}

export interface CreatedBot {
  bot: Bot;
  /** Only this once. */
  key: string;
  mcp_path: string;
}

export interface BotProposal {
  proposal_id: string;
  bot_name: string;
  repo_alias: string;
  title: string;
  reason: string;
  details: string;
  created_at: string;
}
