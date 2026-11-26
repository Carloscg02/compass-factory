"""Pure domain models for Compass Factory."""

from __future__ import annotations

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


@dataclass(frozen=True, slots=True)
class RoleRoutingConfig:
    """Runner and model mapping for an abstract agent role."""

    runner: str
    model: str


@dataclass(frozen=True, slots=True)
class VerificationCommands:
    """Deterministic shell commands resolved for a target repository."""

    worktree_setup_cmd: str = "N/A"
    test_cmd: str = "pytest"
    lint_cmd: str = "ruff check src tests"
    e2e_cmd: str = "N/A"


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


@dataclass(frozen=True, slots=True)
class WorktreeInfo:
    """Metadata describing an isolated Git worktree for a task."""

    task_id: str
    repo_path: Path
    worktree_path: Path
    branch_name: str
    base_ref: str
    setup_executed: bool = False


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
class RunRequest:
    """Provider-agnostic request for executing a single headless agent turn."""

    workspace_dir: Path
    prompt: str
    model: str = "default"
    timeout_sec: int = 900
    read_only: bool = False
    env_overrides: dict[str, str] | None = None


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
    error: str | None = None
    runner: str = ""
    model: str = ""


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
