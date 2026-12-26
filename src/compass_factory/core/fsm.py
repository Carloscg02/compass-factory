"""Pure 2-level FSM rules for task lifecycle status and pluggable pipeline stages."""

from __future__ import annotations

from collections.abc import Sequence

from compass_factory.core.models import (
    PipelineStageConfig,
    StageKind,
    StageOutcome,
    TaskStatus,
)


class InvalidStateTransitionError(ValueError):
    """Raised when attempting an illegal Level-1 TaskStatus transition."""


class InvalidDependencyError(ValueError):
    """Raised when creating a task with an invalid or cyclic dependency."""


class DuplicateIssueTaskError(ValueError):
    """Raised when attempting to enqueue a duplicate task for the same repo issue."""


class DependencyNotMetError(InvalidStateTransitionError):
    """Raised when attempting to run a task before its parent dependency completes."""


class InvalidPipelineConfigError(ValueError):
    """Raised when the Level-2 declarative pipeline stage graph is invalid."""


TERMINAL_STATUSES: frozenset[TaskStatus] = frozenset(
    {
        TaskStatus.COMPLETED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    }
)

VALID_STATUS_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.QUEUED: frozenset({TaskStatus.RUNNING, TaskStatus.CANCELLED, TaskStatus.FAILED}),
    TaskStatus.RUNNING: frozenset(
        {
            TaskStatus.PAUSED_COOLDOWN,
            TaskStatus.AWAITING_APPROVAL,
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.PAUSED_COOLDOWN: frozenset(
        {TaskStatus.RUNNING, TaskStatus.FAILED, TaskStatus.CANCELLED}
    ),
    TaskStatus.AWAITING_APPROVAL: frozenset(
        {
            TaskStatus.AWAITING_APPROVAL,  # The candidate changed: review it again.
            TaskStatus.QUEUED,
            TaskStatus.RUNNING,
            TaskStatus.COMPLETED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.COMPLETED: frozenset(),
    TaskStatus.FAILED: frozenset({TaskStatus.QUEUED, TaskStatus.COMPLETED}),
    TaskStatus.CANCELLED: frozenset({TaskStatus.QUEUED, TaskStatus.COMPLETED}),
}

DEFAULT_PIPELINE_STAGES: tuple[PipelineStageConfig, ...] = (
    PipelineStageConfig(
        id="spec",
        kind=StageKind.AGENT,
        enabled=True,
        role="spec_writer",
        skills=("sdd-workflow",),
        read_only=False,
        max_retries=2,
    ),
    PipelineStageConfig(
        id="build",
        kind=StageKind.AGENT,
        enabled=True,
        role="builder",
        skills=("tdd",),
        read_only=False,
        max_retries=3,
    ),
    PipelineStageConfig(
        id="check",
        kind=StageKind.COMMAND,
        enabled=True,
        commands=("test_cmd", "lint_cmd", "compass check"),
        on_failure_goto="build",
        max_retries=2,
    ),
    PipelineStageConfig(
        id="code_audit",
        kind=StageKind.AGENT,
        enabled=True,
        role="auditor",
        skills=("sdd-workflow",),
        read_only=True,
        on_failure_goto="build",
        on_escalate_goto="spec",
        max_retries=2,
    ),
    PipelineStageConfig(
        id="consolidate",
        kind=StageKind.AGENT,
        enabled=True,
        role="spec_writer",
        skills=("sdd-workflow",),
        read_only=False,
        max_retries=2,
    ),
    PipelineStageConfig(
        id="risk_gate",
        kind=StageKind.GATE,
        enabled=True,
        read_only=True,
        max_retries=1,
    ),
)


def validate_status_transition(current: TaskStatus, target: TaskStatus) -> None:
    """Validate a Level-1 TaskStatus transition or raise InvalidStateTransitionError."""
    allowed = VALID_STATUS_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise InvalidStateTransitionError(
            f"Illegal status transition from {current.value} to {target.value}."
        )


def validate_pipeline_stages(
    stages: Sequence[PipelineStageConfig],
) -> tuple[PipelineStageConfig, ...]:
    """Validate structural integrity of Level-2 pipeline stages."""
    if not stages:
        raise InvalidPipelineConfigError("Pipeline must define at least one stage.")

    by_id: dict[str, PipelineStageConfig] = {}
    for stage in stages:
        if not stage.id or not stage.id.strip():
            raise InvalidPipelineConfigError("Pipeline stage id must not be empty.")
        if stage.id in by_id:
            raise InvalidPipelineConfigError(f"Duplicate pipeline stage id: '{stage.id}'.")
        if stage.kind == StageKind.AGENT and (not stage.role or not stage.role.strip()):
            raise InvalidPipelineConfigError(
                f"Agent stage '{stage.id}' must define a non-empty role."
            )
        if stage.max_retries < 0:
            raise InvalidPipelineConfigError(
                f"Stage '{stage.id}' max_retries must be >= 0."
            )
        by_id[stage.id] = stage

    enabled_ids = {stage.id for stage in stages if stage.enabled}
    if not enabled_ids:
        raise InvalidPipelineConfigError("Pipeline must have at least one enabled stage.")

    for stage in stages:
        if not stage.enabled:
            continue
        for attr_name, target_id in (
            ("on_failure_goto", stage.on_failure_goto),
            ("on_escalate_goto", stage.on_escalate_goto),
        ):
            if target_id is not None and target_id not in enabled_ids:
                raise InvalidPipelineConfigError(
                    f"Stage '{stage.id}' {attr_name}='{target_id}' must reference "
                    "an existing enabled stage."
                )

    return tuple(stages)


def get_first_enabled_stage(stages: Sequence[PipelineStageConfig]) -> PipelineStageConfig:
    """Return the first enabled stage after validating the pipeline."""
    validated = validate_pipeline_stages(stages)
    for stage in validated:
        if stage.enabled:
            return stage
    raise InvalidPipelineConfigError("Pipeline must have at least one enabled stage.")


def resolve_next_stage(
    stages: Sequence[PipelineStageConfig],
    current_stage_id: str,
    outcome: StageOutcome | str = StageOutcome.SUCCESS,
) -> PipelineStageConfig | None:
    """Resolve the next enabled stage given the current stage id and execution outcome."""
    validated = validate_pipeline_stages(stages)
    normalized_outcome = outcome if isinstance(outcome, StageOutcome) else StageOutcome(outcome)

    by_id = {stage.id: stage for stage in validated}
    if current_stage_id not in by_id:
        raise InvalidPipelineConfigError(f"Unknown pipeline stage id: '{current_stage_id}'.")

    current_stage = by_id[current_stage_id]

    if normalized_outcome == StageOutcome.FAILURE:
        if current_stage.on_failure_goto is None:
            return None
        return by_id[current_stage.on_failure_goto]

    if normalized_outcome == StageOutcome.ESCALATE:
        if current_stage.on_escalate_goto is None:
            return None
        return by_id[current_stage.on_escalate_goto]

    found_current = False
    for stage in validated:
        if found_current and stage.enabled:
            return stage
        if stage.id == current_stage_id:
            found_current = True
    return None
