"""Pure domain models for Compass Factory."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path


class TaskStatus(StrEnum):
    """Fixed Level-1 lifecycle states persisted in SQLite."""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PAUSED_COOLDOWN = "PAUSED_COOLDOWN"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class StageKind(StrEnum):
    """Execution kind for a declarative Level-2 pipeline stage."""

    AGENT = "agent"
    COMMAND = "command"
    GATE = "gate"


class StageOutcome(StrEnum):
    """Outcome emitted by a pipeline stage execution."""

    SUCCESS = "success"
    FAILURE = "failure"
    ESCALATE = "escalate"


class SpecDecisionOutcome(StrEnum):
    """Semantic / ADR decision gate outcome parsed from spec stage output."""

    PROCEED = "PROCEED"
    NEEDS_HUMAN_DECISION = "NEEDS_HUMAN_DECISION"


@dataclass(frozen=True, slots=True)
class HumanDecisionPrompt:
    """Structured human decision prompt extracted from spec output."""

    summary: str
    affected_adrs: tuple[str, ...] = ()
    options: tuple[str, ...] = ()
    raw_block: str = ""


@dataclass(frozen=True, slots=True)
class RoleRoutingConfig:
    """Runner and model mapping for an abstract agent role."""

    runner: str
    model: str


@dataclass(frozen=True, slots=True)
class PostEditCheck:
    """Optional post-edit check provided by configuration to capable runners."""

    check: str
    binary: str


@dataclass(frozen=True, slots=True)
class VerificationCommands:
    """Deterministic shell commands resolved for a target repository."""

    worktree_setup_cmd: str = "N/A"
    test_cmd: str = "pytest"
    lint_cmd: str = "ruff check src tests"
    e2e_cmd: str = "N/A"
    extra_checks: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PipelineStageConfig:
    """Declarative definition for a Level-2 pipeline stage."""

    id: str
    kind: StageKind
    enabled: bool = True
    role: str | None = None
    skills: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    read_only: bool = False
    on_failure_goto: str | None = None
    on_escalate_goto: str | None = None
    max_retries: int = 3
    require_approval: bool = False
    prompt_instructions: str | None = None
    decision_gate: bool = False
    inject_context_brief: bool = False
    audit_verdict: bool | None = None
    risk_tiered_review: bool = False
    handoff_output: bool = False
    require_compass_brain: bool = False
    refuter_role: str | None = None


class RddReviewTier(StrEnum):
    """Risk-tiered RDD review intensity level."""

    PASSIVE = "passive"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass(frozen=True, slots=True)
class RddReviewPlan:
    """Proportional 4R RDD review plan derived from diff risk classification."""

    tier: RddReviewTier
    lenses: tuple[str, ...]
    skip_reviewer: bool
    risk_evaluation: RiskEvaluation
    reason: str


@dataclass(frozen=True, slots=True)
class ModelPresetConfig:
    """Named model routing preset overlaying role -> runner/model mappings."""

    name: str
    description: str = ""
    roles: dict[str, RoleRoutingConfig] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class WorkflowProfile:
    """Declarative workflow methodology profile loaded from YAML."""

    name: str
    description: str = ""
    stages: tuple[PipelineStageConfig, ...] = ()
    source: str = "builtin"


@dataclass(frozen=True, slots=True)
class WorkflowMetricsSummary:
    """Comparable execution telemetry aggregated per workflow methodology."""

    workflow_name: str
    total_tasks: int
    completed_tasks: int
    failed_tasks: int
    cancelled_tasks: int
    active_tasks: int
    success_rate: float
    total_cost_usd: float
    avg_cost_usd: float
    total_input_tokens: int
    total_output_tokens: int
    total_cached_tokens: int
    avg_duration_sec: float
    avg_step_runs: float


@dataclass(frozen=True, slots=True)
class RiskPolicyConfig:
    """Risk gate thresholds and protected path rules."""

    auto_merge_low_risk: bool = False
    protected_paths: tuple[str, ...] = ("AGENTS.md", "pyproject.toml", ".github/")
    max_diff_lines: int = 400


@dataclass(frozen=True, slots=True)
class TimeoutConfig:
    """Execution timeout defaults in seconds."""

    agent_timeout_sec: int = 900
    command_timeout_sec: int = 300


DEFAULT_PROTECTED_GOVERNANCE_SURFACES: tuple[str, ...] = (
    # políticas
    "AGENTS.md",
    "CLAUDE.md",
    "factory.yaml",
    ".compass/",
    ".agents/",
    "docs/brain/architecture.md",
    "docs/brain/decisions/",
    "docs/brain/operations/",
    # verificadores
    "evals/",
    "pytest.ini",
    "pyproject.toml",
    "ruff.toml",
    ".ruff.toml",
    "tox.ini",
    "playwright.config.ts",
    "playwright.config.js",
    "vitest.config.ts",
    "eslint.config.js",
    "eslint.config.mjs",
    # workflows / CI / despliegue
    ".github/",
    ".gitlab-ci.yml",
    "workflows/",
    "deploy/",
    "scripts/release.py",
    # hooks / permisos
    ".githooks/",
    ".husky/",
    ".pre-commit-config.yaml",
    "CODEOWNERS",
    "SECURITY.md",
)


@dataclass(frozen=True, slots=True)
class GovernanceConfig:
    """Global-only merge governance configuration for protected repos and surfaces."""

    protected_repos: tuple[str, ...] = ()
    protected_surfaces: tuple[str, ...] = DEFAULT_PROTECTED_GOVERNANCE_SURFACES
    require_verified_repo_identity: bool = True


@dataclass(frozen=True, slots=True)
class RepoIdentity:
    """Verified repository and worktree identity snapshot without mutating Git."""

    repo_path: str
    worktree_path: str | None = None
    git_common_dir: str | None = None
    worktree_common_dir: str | None = None
    remote_name: str = "origin"
    remote_url: str | None = None
    normalized_remote: str | None = None
    pr_url_remote: str | None = None
    head_sha: str | None = None
    is_dirty: bool = False
    package_markers: tuple[str, ...] = ()
    runtime_repo_match: bool = False
    identity_issues: tuple[str, ...] = ()

    @property
    def canonical_id(self) -> str:
        """Return stable repository identifier favoring normalized remote over local path."""
        return self.normalized_remote or self.git_common_dir or self.repo_path


@dataclass(frozen=True, slots=True)
class MergeAuthorization:
    """Explicit human authorization bound to a specific PR and candidate HEAD SHA."""

    approved_by: str
    head_sha: str
    pr_url: str | None = None
    repo_identity: str = ""
    candidate_digest: str | None = None
    note: str = ""
    approved_at: str = ""


@dataclass(frozen=True, slots=True)
class MergeGovernanceReceipt:
    """Auditable merge governance receipt persisted in VerificationEvidence."""

    classification: str
    requires_human_merge_approval: bool
    target_repo_identity: str
    candidate_head_sha: str | None = None
    candidate_digest: str | None = None
    pr_url: str | None = None
    triggered_reasons: tuple[str, ...] = ()
    identity_verified: bool = True
    approved_by: str | None = None
    decision: str | None = None
    recorded_at: str = ""


@dataclass(frozen=True, slots=True)
class MergeGovernanceEvaluation:
    """Pure evaluation result determining whether merge requires explicit human approval."""

    classification: str
    protected: bool
    identity_verified: bool
    requires_explicit_merge_approval: bool
    auto_merge_allowed: bool
    target_repo_identity: str
    triggered_reasons: tuple[str, ...] = ()
    matched_surfaces: tuple[str, ...] = ()
    matched_repos: tuple[str, ...] = ()
    uncertainty_reasons: tuple[str, ...] = ()


class MergeAuthorizationError(PermissionError):
    """Raised when a protected or uncertain-identity merge lacks valid human authorization."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 409,
        reason_code: str = "merge_authorization_required",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.reason_code = reason_code


@dataclass(frozen=True, slots=True)
class BudgetConfig:
    """Per-task call limit, token circuit breaker and cooldown retry cap."""

    max_task_tokens: int = 0
    max_cooldown_retries: int = 3
    # The single per-task call limit. Ten by default.
    max_order_calls: int = 10
    # Legacy monthly/experiment fields: still loaded for compatibility, ignored by tasks.
    max_month_calls: int = 0
    experiment_calls: int = 0
    # The part of the month for agents that cost money in the chat.
    chat_calls: int = 0
    experiment: bool = False
    require_call_limits: bool = False


@dataclass(frozen=True, slots=True)
class DeliveryConfig:
    """Remote Git push and GitHub Pull Request delivery settings."""

    enabled: bool = False
    remote: str = "origin"
    base_branch: str | None = None
    draft_on_high_risk: bool = True
    merge_method: str = "squash"
    delete_branch_on_merge: bool = True
    merge_on_human_approval: bool = False


@dataclass(frozen=True, slots=True)
class TelegramConfig:
    """Telegram Bot API long-polling and authorization settings."""

    enabled: bool = False
    bot_token_env: str = "COMPASS_TELEGRAM_BOT_TOKEN"
    allowed_chat_ids: tuple[int, ...] = ()
    poll_timeout_sec: int = 20
    api_base_url: str = "https://api.telegram.org"
    default_repo: Path | None = None
    repos: dict[str, Path] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DockerMountSpec:
    """Explicit host-to-container bind mount specification."""

    source: str
    target: str
    read_only: bool = False
    runner: str | None = None


@dataclass(frozen=True, slots=True)
class DockerRunnerConfig:
    """Per-turn container isolation settings for DockerAgentRunner."""

    enabled: bool = False
    image: str = "compass-factory-runner:latest"
    binary: str = "docker"
    docker_host: str | None = None
    network: str = "bridge"
    memory_limit: str = "2g"
    cpus: float = 1.0
    pids_limit: int = 256
    user: str | None = None
    workdir_container: str = "/workspace"
    remove_container: bool = True
    cleanup_timeout_sec: int = 5
    seccomp_profile: str | None = None
    extra_mounts: tuple[DockerMountSpec, ...] = ()
    env_passthrough: tuple[str, ...] = ()
    codex_rootless_setfcap: bool = False


@dataclass(frozen=True, slots=True)
class VerifyDockerConfig:
    """Per-command container isolation settings for DockerChecker."""

    enabled: bool = False
    image: str = ""
    binary: str = "docker"
    docker_host: str | None = None
    network: str = "none"
    memory_limit: str = "2g"
    cpus: float = 1.0
    pids_limit: int = 256
    shm_size: str | None = "512m"
    user: str | None = None
    workdir_container: str = "/workspace"
    artifacts_container_dir: str = "/compass-artifacts"
    remove_container: bool = True
    cleanup_timeout_sec: int = 5
    seccomp_profile: str | None = None
    extra_mounts: tuple[DockerMountSpec, ...] = ()
    env_passthrough: tuple[str, ...] = ()


class MergeSyncStatus(StrEnum):
    """Outcome emitted by pre-push Git merge synchronization."""

    SKIPPED_NO_REMOTE = "SKIPPED_NO_REMOTE"
    UP_TO_DATE = "UP_TO_DATE"
    MERGED = "MERGED"
    CONFLICT = "CONFLICT"


class FastForwardSyncStatus(StrEnum):
    """Outcome emitted by safe local repository fast-forward synchronization."""

    SKIPPED_NO_REMOTE = "SKIPPED_NO_REMOTE"
    SKIPPED_DIRTY = "SKIPPED_DIRTY"
    SKIPPED_BRANCH_MISMATCH = "SKIPPED_BRANCH_MISMATCH"
    SKIPPED_NON_FAST_FORWARD = "SKIPPED_NON_FAST_FORWARD"
    UP_TO_DATE = "UP_TO_DATE"
    FAST_FORWARDED = "FAST_FORWARDED"


@dataclass(frozen=True, slots=True)
class GitSyncConfig:
    """Declarative Git remote synchronization and worktree hygiene settings."""

    fetch_before_worktree: bool = True
    remote: str = "origin"
    default_branch: str | None = None
    merge_before_push: bool = True
    max_conflict_resolve_attempts: int = 1
    conflict_resolver_role: str = "builder"
    auto_prune_after_complete: bool = False
    prune_retention_days: int = 7


@dataclass(frozen=True, slots=True)
class GitSyncResult:
    """Result emitted when resolving a worktree base ref against a remote."""

    remote: str
    target_ref: str
    resolved_sha: str
    fetched: bool
    default_branch: str | None


@dataclass(frozen=True, slots=True)
class MergeSyncResult:
    """Result emitted by pre-push merge of the remote default branch."""

    status: MergeSyncStatus
    target_ref: str
    commit_sha: str | None = None
    target_sha: str | None = None
    conflicted_files: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True, slots=True)
class FastForwardSyncResult:
    """Result emitted when safely fast-forwarding a clean local repository."""

    status: FastForwardSyncStatus
    remote: str
    target_ref: str
    previous_sha: str | None = None
    resolved_sha: str | None = None
    fetched: bool = False
    detail: str = ""


@dataclass(frozen=True, slots=True)
class RecentCommitsResult:
    """Read-only bounded git log summary for a target repository ref."""

    target_ref: str
    commits: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PruneItem:
    """Per-worktree decision recorded by WorktreeHygieneService.prune."""

    task_id: str | None
    worktree_path: str
    branch_name: str
    action: str
    reason: str


@dataclass(frozen=True, slots=True)
class PruneReport:
    """Aggregated summary emitted by WorktreeHygieneService.prune."""

    scanned: int
    pruned: int
    skipped: int
    errors: int
    dry_run: bool
    items: tuple[PruneItem, ...]
    artifacts_pruned: int = 0
    artifacts_bytes_freed: int = 0


@dataclass(frozen=True, slots=True)
class ArtifactsConfig:
    """Declarative verification artifact storage, quota, and retention settings."""

    root_dir: Path | None = None
    max_file_bytes: int = 25_000_000
    max_task_bytes: int = 100_000_000
    max_files_per_task: int = 30
    max_diff_bytes: int = 512_000
    scan_dirs: tuple[str, ...] = ("test-results", "playwright-report", "artifacts")
    retention_days: int = 7
    auto_prune_on_complete: bool = False


@dataclass(frozen=True, slots=True)
class WebConfig:
    """HTTP/SSE Control Center server and authentication configuration."""

    host: str = "127.0.0.1"
    port: int = 8787
    token_env: str = "COMPASS_WEB_TOKEN"
    cookie_name: str = "compass_session"
    cookie_secure: bool = True
    static_dir: Path | None = None
    events_path: Path | None = None
    live_logs_dir: Path | None = None
    repos: dict[str, Path] = field(default_factory=dict)
    cors_origins: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class IssueTriggerConfig:
    """Declarative GitHub Issue polling and enqueueing settings."""

    enabled: bool = False
    trigger_label: str = "send-to-factory"
    queued_label: str = "factory-queued"
    remove_trigger_label: bool = False
    comment_on_enqueue: bool = True
    limit: int = 50
    pause_after_spec: bool = False
    workflow: str | None = None


@dataclass(frozen=True, slots=True)
class GitHubIssue:
    """Normalized open GitHub issue returned by IssueTrackerPort."""

    number: int
    title: str
    body: str
    url: str
    labels: tuple[str, ...] = ()
    state: str = "OPEN"
    author: str | None = None


@dataclass(frozen=True, slots=True)
class IssueSyncItem:
    """Per-issue outcome recorded by IssueTriggerService.sync_repo."""

    issue_number: int
    issue_title: str
    issue_url: str
    action: str
    task_id: str | None = None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class IssueSyncReport:
    """Aggregated summary emitted by IssueTriggerService.sync_repo."""

    repo_path: str
    trigger_label: str
    scanned: int
    enqueued: int
    skipped_duplicate: int
    skipped_already_queued: int
    would_enqueue: int
    errors: int
    dry_run: bool
    items: tuple[IssueSyncItem, ...] = ()


@dataclass(frozen=True, slots=True)
class AcceptanceScenario:
    """Observable outcome declared in the control configuration."""

    id: str
    criterion: str
    command: str
    expected_stdout: str
    on_request: bool = False


@dataclass(frozen=True, slots=True)
class AcceptanceConfig:
    mode: str = "off"
    scenarios: tuple[AcceptanceScenario, ...] = ()


@dataclass(frozen=True, slots=True)
class AcceptanceResult:
    id: str
    criterion: str
    status: str
    duration_sec: float
    reason: str


@dataclass(frozen=True, slots=True)
class AcceptanceReceipt:
    mode: str
    status: str
    fingerprint: str
    results: tuple[AcceptanceResult, ...]
    candidate: str = ""


class OperationalFactLevel(StrEnum):
    """Epistemic level of an operational claim."""

    EXAMPLE = "example"
    DECLARED = "declared"
    OBSERVED = "observed"


class OperationalFreshness(StrEnum):
    """Temporal validity state of an operational fact."""

    VALID = "valid"
    EXPIRED = "expired"
    MISSING = "missing"
    UNVERIFIED = "unverified"


class OperationalIssueKind(StrEnum):
    """Structured operational context warning/error classification."""

    MISSING = "missing"
    EXPIRED = "expired"
    CONTRADICTORY = "contradictory"
    EXAMPLE_MISMATCH = "example_mismatch"
    PATH_BLOCKED = "path_blocked"
    PROBE_FAILED = "probe_failed"


@dataclass(frozen=True, slots=True)
class OperationalProbeConfig:
    """Authorized installation-level read-only probe specification."""

    id: str
    command: tuple[str, ...]
    environment: str = "all"
    topic: str | None = None
    fact_key: str = "observed"
    ttl: str = "24h"
    timeout_sec: int = 10
    max_output_bytes: int = 4096
    verify_on_resolve: bool = False


@dataclass(frozen=True, slots=True)
class InstallationOperationalFact:
    """Authorized operational fact declared in global installation config."""

    key: str
    value: str
    topic: str
    environment: str
    level: OperationalFactLevel = OperationalFactLevel.OBSERVED
    source: str = "install:config"
    observed_at: str | None = None
    ttl: str | None = None


@dataclass(frozen=True, slots=True)
class ProjectOperationalConfig:
    """Isolated per-project operational facts and read-only probes."""

    project_key: str
    repo_path: str | None = None
    facts: tuple[InstallationOperationalFact, ...] = ()
    probes: tuple[OperationalProbeConfig, ...] = ()


@dataclass(frozen=True, slots=True)
class OperationalContextConfig:
    """Cascaded configuration governing on-demand operational context resolution."""

    enabled: bool = True
    default_environment: str | None = None
    max_chars: int = 2400
    compact_max_chars: int = 1400
    discovery_probe_timeout_sec: int = 10
    projects: dict[str, ProjectOperationalConfig] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class OperationalSheetRef:
    """Single row parsed from docs/brain/operations/index.md."""

    topic: str
    applicable_tasks: tuple[str, ...]
    environment: str
    relative_path: str


@dataclass(frozen=True, slots=True)
class OperationalFact:
    """Resolved operational claim annotated with source, freshness, and level."""

    topic: str
    key: str
    value: str
    level: OperationalFactLevel
    source: str
    environment: str
    observed_at: str | None = None
    ttl: str | None = None
    valid_until: str | None = None
    freshness: OperationalFreshness = OperationalFreshness.UNVERIFIED
    verification_method: str | None = None


@dataclass(frozen=True, slots=True)
class OperationalIssue:
    """Detected omission, expiry, contradiction, or security boundary violation."""

    kind: OperationalIssueKind
    topic: str
    environment: str
    key: str | None = None
    message: str = ""
    sources: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class OperationalOmission:
    """Explicit trace explaining why a sheet or detail was omitted."""

    item: str
    reason: str


@dataclass(frozen=True, slots=True)
class OperationalProbeResult:
    """Normalized outcome emitted by OperationalProbePort."""

    probe_id: str
    ok: bool
    value: str | None = None
    error: str | None = None
    observed_at: str = ""
    duration_sec: float = 0.0
    redactions_applied: int = 0


@dataclass(frozen=True, slots=True)
class OperationalContextReceipt:
    """Secret-free persistence receipt stored inside VerificationEvidence."""

    environment: str | None = None
    selected_sheets: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    facts_count: int = 0
    issues: tuple[str, ...] = ()
    omissions: tuple[str, ...] = ()
    redactions_applied: int = 0
    fingerprint: str = ""
    resolved_at: str = ""


@dataclass(frozen=True, slots=True)
class OperationalContextBundle:
    """Complete resolved operational context bundle for a single stage or turn."""

    environment: str | None
    selected_sheets: tuple[str, ...]
    facts: tuple[OperationalFact, ...]
    issues: tuple[OperationalIssue, ...]
    omissions: tuple[OperationalOmission, ...]
    redactions_applied: int
    receipt: OperationalContextReceipt
    discovery_deltas: tuple[str, ...] = ()

    @property
    def has_content(self) -> bool:
        """Return True when relevant sheets, facts, issues, or discovery deltas exist."""
        return bool(self.selected_sheets or self.facts or self.issues or self.discovery_deltas)


class VerificationVehicleKind(StrEnum):
    """Closed verification vehicle taxonomy shared across Discovery, SDD, and ODD."""

    EXISTING_TEST = "existing-test"
    NEW_SEAM_TEST = "new-seam-test"
    INVARIANT = "invariant"
    VISUAL_CHECK = "visual-check"
    MANUAL_ONLY = "manual-only"


@dataclass(frozen=True, slots=True)
class AcceptanceCriterion:
    """Single observable acceptance criterion bound to a closed verification vehicle."""

    id: str
    criterion: str
    vehicle_kind: VerificationVehicleKind
    vehicle_raw: str
    invariant_id: str | None = None
    target: str = ""
    essential: bool = True
    pending_coverage: str = ""
    source_stage: str = ""
    # Structured YAML objectives are literal test identifiers, never prose citations.
    target_literal: bool = False
    # Planner rows without an explicit id get a stable generated id; merge uses this to
    # recognize a repeated unnamed plan instead of duplicating its criteria.
    auto_id: bool = field(default=False, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class CriteriaContract:
    """Structured contract of observable criteria and pending coverage gaps."""

    criteria: tuple[AcceptanceCriterion, ...] = ()
    pending_coverage: tuple[str, ...] = ()
    validation_issues: tuple[str, ...] = ()
    source_stage: str = ""

    @property
    def has_content(self) -> bool:
        """Return True when any criteria, pending coverage notes, or issues exist."""
        return bool(self.criteria or self.pending_coverage or self.validation_issues)

    @property
    def has_essential_manual_only(self) -> bool:
        """Return True if any essential criterion relies on manual-only verification."""
        return any(
            item.essential and item.vehicle_kind is VerificationVehicleKind.MANUAL_ONLY
            for item in self.criteria
        )

    @property
    def has_essential_visual_check(self) -> bool:
        """Return True if any essential criterion requires a human visual check."""
        return any(
            item.essential and item.vehicle_kind is VerificationVehicleKind.VISUAL_CHECK
            for item in self.criteria
        )

    @property
    def auto_merge_veto_reason(self) -> str | None:
        """Return deterministic risk rule name when criteria forbid auto_merge."""
        if self.has_essential_manual_only:
            return "criteria:essential-manual-only"
        if self.validation_issues:
            return "criteria:validation-issues"
        if self.has_essential_visual_check:
            return "criteria:essential-visual-check"
        return None


@dataclass(frozen=True, slots=True)
class FactoryConfig:
    """Effective resolved configuration for a target repository."""

    db_path: Path
    worktree_base_dir: Path
    brain_path: Path | None
    commands: VerificationCommands
    roles: dict[str, RoleRoutingConfig] = field(default_factory=dict)
    stages: tuple[PipelineStageConfig, ...] = ()
    timeouts: TimeoutConfig = field(default_factory=TimeoutConfig)
    risk_policy: RiskPolicyConfig = field(default_factory=RiskPolicyConfig)
    delivery: DeliveryConfig = field(default_factory=DeliveryConfig)
    telegram: TelegramConfig = field(default_factory=TelegramConfig)
    docker: DockerRunnerConfig = field(default_factory=DockerRunnerConfig)
    verify_docker: VerifyDockerConfig = field(default_factory=VerifyDockerConfig)
    git_sync: GitSyncConfig = field(default_factory=GitSyncConfig)
    issues: IssueTriggerConfig = field(default_factory=IssueTriggerConfig)
    artifacts: ArtifactsConfig = field(default_factory=ArtifactsConfig)
    web: WebConfig = field(default_factory=WebConfig)
    workflow: str = "sdd"
    workflows_dir: Path | None = None
    active_preset: str | None = None
    presets: dict[str, ModelPresetConfig] = field(default_factory=dict)
    model_catalog: dict[str, tuple[str, ...]] = field(default_factory=dict)
    acceptance: AcceptanceConfig = field(default_factory=AcceptanceConfig)
    operational_context: OperationalContextConfig = field(default_factory=OperationalContextConfig)
    budget: BudgetConfig = field(default_factory=BudgetConfig)
    governance: GovernanceConfig = field(default_factory=GovernanceConfig)
    post_edit_check: PostEditCheck | None = None


@dataclass(frozen=True, slots=True)
class TaskRecord:
    """Persistent task state stored in the task queue."""

    task_id: str
    repo_path: str
    title: str
    status: TaskStatus
    current_stage: str
    paused_from_stage: str | None
    retry_after: str | None
    worktree_path: str | None
    branch_name: str | None
    error: str | None
    total_input_tokens: int
    total_output_tokens: int
    total_cached_tokens: int
    total_cost_usd: float
    created_at: str
    updated_at: str
    pr_url: str | None = None
    context_brief: str | None = None
    pause_after_spec: bool = False
    pending_decision_json: str | None = None
    depends_on_task_id: str | None = None
    workflow_name: str = "sdd"
    model_preset: str | None = None
    role_overrides_json: str | None = None
    verification_evidence_json: str | None = None
    source_issue_number: int | None = None
    source_issue_url: str | None = None
    base_ref: str | None = None
    parked_at: str | None = None
    parked_reason: str | None = None
    retry_state_json: str | None = None
    contract_json: str | None = None
    enable_refuter: bool = False


@dataclass(frozen=True, slots=True)
class StageResult:
    """What a pipeline stage returns for the loop to decide what comes next."""

    outcome: StageOutcome
    feedback: str | None = None
    stopped: TaskRecord | None = None  # Already paused or failed, so the loop ends here.
    decision: HumanDecisionPrompt | None = None
    auto_merge: bool = False


class FailureCause(StrEnum):
    """Deterministic classification of why a FAILED task stopped."""

    DELIVERY = "delivery"
    GIT_SYNC = "git_sync"
    AUDIT = "audit"
    CHECK = "check"
    AGENT = "agent"
    DEPENDENCY = "dependency"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class RetryStageOption:
    """Candidate target stage offered when recovering a FAILED task."""

    stage_id: str
    label: str
    description: str
    recommended: bool = False
    delivery_only: bool = False
    clean_audit: bool = False


@dataclass(frozen=True, slots=True)
class DeliveryEffectsSummary:
    """Observed commit/branch/PR effects from an interrupted or partial delivery."""

    has_commit: bool = False
    has_remote_branch: bool = False
    pr_url: str | None = None
    pr_state: str | None = None
    pending_delivery: bool = False


@dataclass(frozen=True, slots=True)
class WorktreeIntegrityStatus:
    """Non-destructive integrity check result for a recoverable task worktree."""

    worktree_exists: bool
    branch_exists: bool
    branch_matches: bool
    repo_matches: bool
    has_merge_conflict: bool
    base_ref_resolvable: bool
    workflow_available: bool
    issues: tuple[str, ...] = ()
    recovery_options: tuple[str, ...] = ()
    current_branch: str | None = None
    base_ref: str | None = None


@dataclass(frozen=True, slots=True)
class RecoverableChangesSummary:
    """Summary of recoverable branch, files, and spec/plan/tasks artifacts."""

    worktree_path: str | None
    branch_name: str | None
    changed_files: tuple[str, ...] = ()
    untracked_files: tuple[str, ...] = ()
    added_lines: int = 0
    deleted_lines: int = 0
    has_uncommitted_changes: bool = False
    spec_files: tuple[str, ...] = ()
    has_spec_artifacts: bool = False
    pr_url: str | None = None


@dataclass(frozen=True, slots=True)
class TaskRetryDiagnostics:
    """Complete deterministic diagnostics and recovery options for a task."""

    task_id: str
    task_status: TaskStatus
    failed_stage: str
    failure_reason: str
    failure_cause: FailureCause
    previous_attempts: dict[str, int]
    total_attempts: int
    total_cost_usd: float
    total_tokens: int
    evidence_summary: str
    evidence_stale: bool
    checks_passed: bool | None
    artifact_paths: tuple[str, ...]
    recoverable_changes: RecoverableChangesSummary
    delivery_effects: DeliveryEffectsSummary
    integrity: WorktreeIntegrityStatus
    recommended_stage: str | None
    recommended_reason: str
    target_options: tuple[RetryStageOption, ...]
    dependency_met: bool
    dependency_error: str | None
    can_retry: bool
    parked: bool = False
    parked_at: str | None = None
    parked_reason: str | None = None
    current_role_overrides: dict[str, RoleRoutingConfig] = field(default_factory=dict)
    retry_history: tuple[dict[str, object], ...] = ()
    pause: dict[str, object] | None = None
    order_change: str | None = None


class _UnsetType:
    """Sentinel type distinguishing omitted update parameters from explicit None."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "UNSET"


UNSET = _UnsetType()


class BacklogItemKind(StrEnum):
    """Granularity kind for an integrated backlog item (1-level phase -> feature)."""

    FEATURE = "feature"
    PHASE = "phase"


class BacklogItemStatus(StrEnum):
    """Lifecycle status for a persistent backlog item."""

    OPEN = "OPEN"
    IN_DISCOVERY = "IN_DISCOVERY"
    QUEUED = "QUEUED"
    DONE = "DONE"
    ARCHIVED = "ARCHIVED"


class BacklogPriority(StrEnum):
    """Operational priority levels for backlog ordering."""

    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


@dataclass(frozen=True, slots=True)
class BacklogSplitProposal:
    """Structured child spec proposal extracted from a Discovery phase split."""

    title: str
    summary: str = ""
    details_md: str = ""
    priority: BacklogPriority = BacklogPriority.P2
    # Ids of the criteria that this part keeps and, optionally, a narrower scope.
    criteria: tuple[str, ...] = ()
    allowed: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BacklogItemRecord:
    """Persistent backlog phase or feature item stored in SQLite."""

    item_id: str
    repo_alias: str
    repo_path: str
    parent_id: str | None
    kind: BacklogItemKind
    title: str
    summary: str
    details_md: str
    priority: BacklogPriority
    status: BacklogItemStatus
    position: int
    discovery_session_id: str | None
    task_id: str | None
    source_key: str | None
    created_at: str
    updated_at: str
    import_base_title: str | None = None
    import_base_details_md: str | None = None
    import_base_priority: BacklogPriority | None = None
    # First order that this item is a part of. Set only when splitting.
    origin_key: str | None = None


@dataclass(frozen=True, slots=True)
class BacklogImportConflict:
    """Field-level conflict detected during Markdown import without overwriting local edits."""

    item_id: str
    source_key: str
    title: str
    fields: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BacklogImportItemResult:
    """Outcome of atomically reconciling one imported backlog item."""

    item: BacklogItemRecord
    changed: bool
    conflict_fields: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BacklogImportReport:
    """Summary returned by BacklogService.import_from_markdown."""

    repo_alias: str
    file_path: str
    scanned: int
    created: int
    skipped_existing: int
    items: tuple[BacklogItemRecord, ...] = ()
    updated: int = 0
    conflicts: tuple[BacklogImportConflict, ...] = ()
    conflicted: int = 0

    def __post_init__(self) -> None:
        if self.conflicted == 0 and self.conflicts:
            object.__setattr__(self, "conflicted", len(self.conflicts))


class DiscoveryStatus(StrEnum):
    """Lifecycle states for a pre-spec conversational Discovery session."""

    ACTIVE = "ACTIVE"
    CONFIRMED = "CONFIRMED"
    DISCARDED = "DISCARDED"


@dataclass(frozen=True, slots=True)
class DiscoveryTurn:
    """Single conversational turn recorded in a Discovery session."""

    role: str
    content: str
    created_at: str


@dataclass(frozen=True, slots=True)
class DiscoverySessionRecord:
    """Persistent pre-spec Discovery session stored in SQLite."""

    session_id: str
    chat_id: int
    repo_alias: str
    repo_path: str
    initial_idea: str
    status: DiscoveryStatus
    turns: tuple[DiscoveryTurn, ...]
    latest_brief: str | None
    created_task_id: str | None
    total_input_tokens: int
    total_output_tokens: int
    total_cached_tokens: int
    total_cost_usd: float
    created_at: str
    updated_at: str
    backlog_item_id: str | None = None
    latest_split: tuple[BacklogSplitProposal, ...] = ()


@dataclass(frozen=True, slots=True)
class StepRunInput:
    """Input payload to record a single pipeline stage execution."""

    stage_id: str
    role: str | None = None
    runner: str | None = None
    model: str | None = None
    attempt: int = 1
    exit_code: int = 0
    status: str = "success"
    duration_sec: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    summary: str | None = None
    error: str | None = None
    audit_report: dict | None = None
    handoff_text: str | None = None
    full_output: str | None = None
    session_id: str | None = None


def is_legacy_truncated_summary(summary: str | None) -> bool:
    """Detect historical summaries cut at the legacy 400/3000-char boundaries."""
    if not summary or not summary.endswith("..."):
        return False
    return len(summary) in {403, 3003}


@dataclass(frozen=True, slots=True)
class StepRunRecord:
    """Persistent record of an executed pipeline stage attempt."""

    id: int
    task_id: str
    stage_id: str
    role: str | None
    runner: str | None
    model: str | None
    attempt: int
    exit_code: int
    status: str
    duration_sec: float
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    cost_usd: float
    summary: str | None
    error: str | None
    created_at: str
    handoff_text: str | None = None
    has_full_output: bool = False
    output_char_count: int | None = None
    summary_truncated: bool = False
    session_id: str | None = None


@dataclass(frozen=True, slots=True)
class StepRunOutput:
    """Full persisted output for a single pipeline stage attempt."""

    step_id: int
    task_id: str
    stage_id: str
    output: str
    char_count: int


@dataclass(frozen=True, slots=True)
class WorktreeInfo:
    """Metadata describing an isolated Git worktree for a task."""

    task_id: str
    repo_path: Path
    worktree_path: Path
    branch_name: str
    base_ref: str
    setup_executed: bool = False


@dataclass(frozen=True, slots=True)
class WorktreeInspection:
    """Read-only inspection of a task's worktree, branch, base revision, and changes."""

    worktree_exists: bool
    branch_exists: bool
    branch_matches: bool
    repo_matches: bool
    has_merge_conflict: bool
    base_ref_resolvable: bool
    current_branch: str | None = None
    resolved_base_ref: str | None = None
    has_commit_ahead: bool = False
    has_remote_branch: bool = False
    changed_files: tuple[str, ...] = ()
    untracked_files: tuple[str, ...] = ()
    added_lines: int = 0
    deleted_lines: int = 0
    spec_files: tuple[str, ...] = ()
    issues: tuple[str, ...] = ()


class RunStatus(StrEnum):
    """Normalized execution status emitted by an AgentRunnerPort."""

    SUCCESS = "success"
    ERROR = "error"
    TIMEOUT = "timeout"
    COOLDOWN = "cooldown"


class RiskLevel(StrEnum):
    """Deterministic risk classification for a task's changeset."""

    LOW_RISK = "low_risk"
    HIGH_RISK = "high_risk"


@dataclass(frozen=True, slots=True)
class RiskEvaluation:
    """Deterministic risk gate evaluation result."""

    level: RiskLevel
    requires_human_approval: bool
    auto_merge_allowed: bool
    changed_files: tuple[str, ...]
    added_lines: int
    deleted_lines: int
    total_diff_lines: int
    triggered_rules: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class WorktreeSnapshot:
    """Captured file contents of a worktree before a read-only stage."""

    head_sha: str
    tracked_files: dict[str, bytes]
    untracked_files: dict[str, bytes]
    symlinks: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class CommandCheckResult:
    """Result from executing one deterministic verification command."""

    command: str
    exit_code: int
    stdout: str
    stderr: str
    duration_sec: float
    passed: bool


@dataclass(frozen=True, slots=True)
class StageCheckReport:
    """Aggregated deterministic verification report for a COMMAND stage."""

    passed: bool
    results: tuple[CommandCheckResult, ...]
    failure_summary: str | None = None


@dataclass(frozen=True, slots=True)
class FileDiffDetail:
    """Per-file Git diff metadata including added content lines for anti-gaming checks."""

    path: str
    status: str
    added_lines: int
    deleted_lines: int
    added_content_lines: tuple[str, ...] = ()
    deleted_content_lines: tuple[str, ...] = ()
    base_content: str | None = None
    candidate_content: str | None = None
    content_truncated: bool = False


@dataclass(frozen=True, slots=True)
class TamperingReport:
    """Deterministic Anti-Gaming inspection report over a candidate diff."""

    flagged: bool
    deleted_test_files: tuple[str, ...] = ()
    modified_test_files: tuple[str, ...] = ()
    added_skip_markers: tuple[str, ...] = ()
    modified_check_configs: tuple[str, ...] = ()
    added_suppressions: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()

    @property
    def is_flagged(self) -> bool:
        """Return True if flagged or any violation collection/reason indicates tampering."""
        return bool(
            self.flagged
            or self.deleted_test_files
            or self.modified_test_files
            or self.added_skip_markers
            or self.modified_check_configs
            or self.added_suppressions
            or self.reasons
        )


@dataclass(frozen=True, slots=True)
class CheckEvidenceItem:
    """Normalized deterministic verification check record."""

    command: str
    passed: bool
    exit_code: int
    duration_sec: float
    error_excerpt: str | None = None


@dataclass(frozen=True, slots=True)
class EvidenceArtifact:
    """Extensible reference to a verification artifact (e.g. screenshot or video)."""

    path: str
    kind: str
    mime_type: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None
    stage_id: str | None = None
    attempt: int | None = None
    build_digest: str | None = None
    diagnostic: bool = False


class BaseRedStatus(StrEnum):
    """Deterministic Base-Red shadow verification outcome."""

    FAIL_THEN_PASS = "fail_then_pass"
    PASS_THEN_PASS = "pass_then_pass"
    INCONCLUSIVE = "inconclusive"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class BaseRedReceipt:
    """Shadow Base-Red verification receipt persisted inside VerificationEvidence."""

    mode: str = "shadow"
    status: BaseRedStatus = BaseRedStatus.SKIPPED
    base_ref: str = ""
    test_files: tuple[str, ...] = ()
    command: str = ""
    base_exit_code: int | None = None
    candidate_passed: bool | None = None
    duration_sec: float = 0.0
    reason: str = ""
    error_excerpt: str | None = None


@dataclass(frozen=True, slots=True)
class CriterionTest:
    """Outcome of one test cited by an acceptance criterion."""

    id: str
    status: str
    project: str = ""


@dataclass(frozen=True, slots=True)
class VerificationEvidence:
    """Structured verification and anti-gaming receipt for a pipeline task."""

    stage_id: str
    checks: tuple[CheckEvidenceItem, ...] = ()
    all_checks_passed: bool = False
    tampering: TamperingReport = field(default_factory=lambda: TamperingReport(flagged=False))
    risk_level: RiskLevel | None = None
    triggered_risk_rules: tuple[str, ...] = ()
    exception_summary: str | None = None
    artifacts: tuple[EvidenceArtifact, ...] = ()
    recorded_at: str = ""
    acceptance: AcceptanceReceipt | None = None
    candidate_digest: str | None = None
    attempt: int | None = None
    evidence_stale: bool = False
    missing_captures: tuple[str, ...] = ()
    operational_context: OperationalContextReceipt | None = None
    criteria: CriteriaContract | None = None
    criterion_tests: tuple[CriterionTest, ...] | None = None
    base_red: BaseRedReceipt | None = None
    merge_governance: MergeGovernanceReceipt | None = None
    contract_revision: str | None = None
    # What the checks ran on, if consolidating only documents moved `candidate_digest` since.
    checked_digest: str | None = None
    # It was valid until a delivery brought what others had merged. A retry needs to know it.
    stale_by_sync: bool = False
    captured_labels: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RunRequest:
    """Provider-agnostic request for executing a single headless agent turn."""

    workspace_dir: Path
    prompt: str
    model: str = "default"
    timeout_sec: int = 900
    read_only: bool = False
    env_overrides: dict[str, str] | None = None
    on_output_line: Callable[[str, str], None] | None = field(
        default=None,
        compare=False,
        repr=False,
    )
    post_edit_check: PostEditCheck | None = None
    # The project is mounted without write access: a read-only turn cannot change it.
    write_protected: bool = False
    # Conversation of the same agent to continue. An agent that cannot do it starts a new one.
    session_id: str | None = None


@dataclass(frozen=True, slots=True)
class TaskQuestionAnswer:
    """Read-only Q&A response for an existing pipeline task."""

    task_id: str
    answer: str
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    runner: str = ""
    model: str = ""


@dataclass(frozen=True, slots=True)
class RunResult:
    """Normalized output, metrics, and error metadata from an agent turn."""

    status: RunStatus
    exit_code: int
    output: str
    raw_stdout: str = ""
    raw_stderr: str = ""
    duration_sec: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    retry_after_sec: int | None = None
    quota_exhausted: bool = False
    error: str | None = None
    runner: str = ""
    model: str = ""
    check_events: tuple[str, ...] = ()
    session_id: str | None = None


@dataclass(frozen=True, slots=True)
class NotificationEvent:
    """Lifecycle event emitted by the orchestrator for external notifiers."""

    event_type: str
    task_id: str
    repo_path: str
    title: str
    status: TaskStatus
    stage_id: str
    total_cost_usd: float
    message: str
    created_at: str
    pr_url: str | None = None
    decision_options: tuple[str, ...] = ()
    needs_answer: bool = False
    evidence: VerificationEvidence | None = None
    candidate_head_sha: str | None = None
    merge_governance_required: bool = False
    hitl_code: str | None = None
    hitl_action: str | None = None
    hitl_merge: bool = False
    hitl_ttl_sec: int | None = None


@dataclass(frozen=True, slots=True)
class PrDeliveryResult:
    """Outcome emitted by a PrDeliveryPort implementation."""

    branch_name: str
    pr_url: str | None
    draft: bool = False
    merged: bool = False
    action: str = "noop"


@dataclass(frozen=True, slots=True)
class TelegramInlineButton:
    """Inline keyboard button attached to an outbound Telegram message."""

    text: str
    callback_data: str


@dataclass(frozen=True, slots=True)
class TelegramUpdate:
    """Normalized inbound message or callback_query update from Telegram Bot API."""

    update_id: int
    chat_id: int
    text: str | None = None
    callback_query_id: str | None = None
    callback_data: str | None = None
    message_id: int | None = None


@dataclass(frozen=True, slots=True)
class TelegramPollSummary:
    """Aggregated telemetry returned by TelegramBotService.run_loop."""

    cycles: int = 0
    updates_processed: int = 0
    commands_executed: int = 0
    callbacks_executed: int = 0
    unauthorized_ignored: int = 0
    errors: int = 0
    stopped_by_signal: bool = False
    last_update_id: int | None = None


@dataclass(frozen=True, slots=True)
class WorkerRunSummary:
    """Aggregated telemetry returned by FactoryWorker.run_loop."""

    recovered_tasks: int = 0
    processed_tasks: int = 0
    completed_tasks: int = 0
    failed_tasks: int = 0
    paused_tasks: int = 0
    awaiting_approval_tasks: int = 0
    idle_cycles: int = 0
    stopped_by_signal: bool = False
    last_task_id: str | None = None
    issues_enqueued: int = 0
