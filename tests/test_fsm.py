import pytest

from compass_factory.core.fsm import (
    DEFAULT_PIPELINE_STAGES,
    InvalidPipelineConfigError,
    InvalidStateTransitionError,
    get_first_enabled_stage,
    resolve_next_stage,
    validate_pipeline_stages,
    validate_status_transition,
)
from compass_factory.core.models import PipelineStageConfig, StageKind, StageOutcome, TaskStatus


def test_task_status_has_exactly_seven_lifecycle_states() -> None:
    assert [s.value for s in TaskStatus] == [
        "QUEUED",
        "RUNNING",
        "PAUSED_COOLDOWN",
        "AWAITING_APPROVAL",
        "COMPLETED",
        "FAILED",
        "CANCELLED",
    ]


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (TaskStatus.QUEUED, TaskStatus.RUNNING),
        (TaskStatus.QUEUED, TaskStatus.CANCELLED),
        (TaskStatus.QUEUED, TaskStatus.FAILED),
        (TaskStatus.RUNNING, TaskStatus.PAUSED_COOLDOWN),
        (TaskStatus.RUNNING, TaskStatus.AWAITING_APPROVAL),
        (TaskStatus.RUNNING, TaskStatus.COMPLETED),
        (TaskStatus.RUNNING, TaskStatus.FAILED),
        (TaskStatus.RUNNING, TaskStatus.CANCELLED),
        (TaskStatus.PAUSED_COOLDOWN, TaskStatus.RUNNING),
        (TaskStatus.PAUSED_COOLDOWN, TaskStatus.FAILED),
        (TaskStatus.PAUSED_COOLDOWN, TaskStatus.CANCELLED),
        (TaskStatus.AWAITING_APPROVAL, TaskStatus.RUNNING),
        (TaskStatus.AWAITING_APPROVAL, TaskStatus.COMPLETED),
        (TaskStatus.AWAITING_APPROVAL, TaskStatus.FAILED),
        (TaskStatus.AWAITING_APPROVAL, TaskStatus.CANCELLED),
        (TaskStatus.FAILED, TaskStatus.QUEUED),
        (TaskStatus.FAILED, TaskStatus.COMPLETED),
        (TaskStatus.CANCELLED, TaskStatus.QUEUED),
        (TaskStatus.CANCELLED, TaskStatus.COMPLETED),
    ],
)
def test_validate_status_transition_allows_valid_lifecycle_edges(
    current: TaskStatus, target: TaskStatus
) -> None:
    validate_status_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (TaskStatus.QUEUED, TaskStatus.COMPLETED),
        (TaskStatus.QUEUED, TaskStatus.PAUSED_COOLDOWN),
        (TaskStatus.PAUSED_COOLDOWN, TaskStatus.COMPLETED),
        (TaskStatus.COMPLETED, TaskStatus.RUNNING),
        (TaskStatus.FAILED, TaskStatus.RUNNING),
        (TaskStatus.FAILED, TaskStatus.CANCELLED),
        (TaskStatus.CANCELLED, TaskStatus.RUNNING),
    ],
)
def test_validate_status_transition_rejects_illegal_transitions(
    current: TaskStatus, target: TaskStatus
) -> None:
    with pytest.raises(InvalidStateTransitionError):
        validate_status_transition(current, target)


def test_default_pipeline_stages_are_valid_and_ordered() -> None:
    validated = validate_pipeline_stages(DEFAULT_PIPELINE_STAGES)
    assert [stage.id for stage in validated] == [
        "spec",
        "build",
        "check",
        "code_audit",
        "consolidate",
        "risk_gate",
    ]
    first = get_first_enabled_stage(validated)
    assert first.id == "spec"


def test_pipeline_supports_inserting_cybersecurity_stages_and_resolving_outcomes() -> None:
    stages = [
        PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="spec_writer"),
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
        PipelineStageConfig(
            id="security_sast",
            kind=StageKind.COMMAND,
            commands=("bandit -r src",),
            on_failure_goto="build",
        ),
        PipelineStageConfig(
            id="security_audit",
            kind=StageKind.AGENT,
            role="auditor",
            skills=("cybersecurity-review",),
            read_only=True,
            on_failure_goto="build",
            on_escalate_goto="spec",
        ),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, read_only=True),
    ]
    validate_pipeline_stages(stages)

    next_after_build = resolve_next_stage(stages, "build", StageOutcome.SUCCESS)
    assert next_after_build is not None
    assert next_after_build.id == "security_sast"

    next_after_sast_fail = resolve_next_stage(stages, "security_sast", "failure")
    assert next_after_sast_fail is not None
    assert next_after_sast_fail.id == "build"

    next_after_sec_escalate = resolve_next_stage(stages, "security_audit", "escalate")
    assert next_after_sec_escalate is not None
    assert next_after_sec_escalate.id == "spec"

    assert resolve_next_stage(stages, "risk_gate", StageOutcome.SUCCESS) is None


def test_pipeline_skips_disabled_stages() -> None:
    stages = [
        PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="spec_writer", enabled=False),
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder", enabled=True),
        PipelineStageConfig(
            id="check",
            kind=StageKind.COMMAND,
            commands=("pytest",),
            enabled=False,
        ),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE, enabled=True),
    ]
    validate_pipeline_stages(stages)

    first = get_first_enabled_stage(stages)
    assert first.id == "build"

    after_build = resolve_next_stage(stages, "build", StageOutcome.SUCCESS)
    assert after_build is not None
    assert after_build.id == "risk_gate"


def test_validate_pipeline_stages_rejects_broken_graphs() -> None:
    # No enabled stages
    with pytest.raises(InvalidPipelineConfigError):
        validate_pipeline_stages(
            [
                PipelineStageConfig(
                    id="spec", kind=StageKind.AGENT, role="spec_writer", enabled=False
                )
            ]
        )

    # Duplicate stage IDs
    with pytest.raises(InvalidPipelineConfigError):
        validate_pipeline_stages(
            [
                PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="spec_writer"),
                PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="builder"),
            ]
        )

    # Agent stage without role
    with pytest.raises(InvalidPipelineConfigError):
        validate_pipeline_stages(
            [PipelineStageConfig(id="spec", kind=StageKind.AGENT, role=None)]
        )

    # on_failure_goto targeting nonexistent stage
    with pytest.raises(InvalidPipelineConfigError):
        validate_pipeline_stages(
            [
                PipelineStageConfig(
                    id="check",
                    kind=StageKind.COMMAND,
                    commands=("pytest",),
                    on_failure_goto="missing",
                )
            ]
        )

    # on_escalate_goto targeting disabled stage
    with pytest.raises(InvalidPipelineConfigError):
        validate_pipeline_stages(
            [
                PipelineStageConfig(
                    id="spec", kind=StageKind.AGENT, role="spec_writer", enabled=False
                ),
                PipelineStageConfig(
                    id="code_audit",
                    kind=StageKind.AGENT,
                    role="auditor",
                    on_escalate_goto="spec",
                ),
            ]
        )
