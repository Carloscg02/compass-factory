"""TDD tests for require_approval checkpoints, governance, and resilient notifications."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.fsm import (
    DEFAULT_PIPELINE_STAGES,
    InvalidPipelineConfigError,
    InvalidStateTransitionError,
)
from compass_factory.core.models import (
    FactoryConfig,
    NotificationEvent,
    PipelineStageConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.ports.notifier import NotifierPort


class FakeAgentRunner:
    """Deterministic fake AgentRunnerPort recording calls and running scripted handlers."""

    def __init__(
        self,
        name: str,
        handler: Callable[[RunRequest, int], RunResult],
    ) -> None:
        self.name = name
        self._handler = handler
        self.calls: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.calls.append(request)
        return self._handler(request, len(self.calls))


class RecordingNotifier:
    """In-memory NotifierPort capturing emitted events."""

    def __init__(self) -> None:
        self.events: list[NotificationEvent] = []

    def notify(self, event: NotificationEvent) -> None:
        self.events.append(event)


class FailingNotifier:
    """NotifierPort that always raises to verify orchestrator fault isolation."""

    def notify(self, event: NotificationEvent) -> None:
        _ = event
        raise RuntimeError("network down")


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "AGENTS.md").write_text("# Policy\n", encoding="utf-8")
    (repo_path / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    (repo_path / "test_app.py").write_text(
        "from app import add\n\ndef test_add() -> None:\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _stages_with_spec_checkpoint() -> tuple[PipelineStageConfig, ...]:
    patched: list[PipelineStageConfig] = []
    for stage in DEFAULT_PIPELINE_STAGES:
        if stage.id == "spec":
            patched.append(
                PipelineStageConfig(
                    id="spec",
                    kind=stage.kind,
                    enabled=True,
                    role=stage.role,
                    skills=stage.skills,
                    read_only=stage.read_only,
                    max_retries=stage.max_retries,
                    require_approval=True,
                )
            )
        elif stage.id == "check":
            patched.append(
                PipelineStageConfig(
                    id="check",
                    kind=StageKind.COMMAND,
                    enabled=True,
                    commands=("test_cmd",),
                    on_failure_goto="build",
                    max_retries=stage.max_retries,
                )
            )
        else:
            patched.append(stage)
    return tuple(patched)


def _make_config(
    tmp_path: Path,
    *,
    stages: tuple[PipelineStageConfig, ...] | None = None,
) -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd=f'"{sys.executable}" -m pytest -q',
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig(runner="fake-writer", model="model-a"),
            "builder": RoleRoutingConfig(runner="fake-builder", model="model-a"),
            "auditor": RoleRoutingConfig(runner="fake-auditor", model="model-b"),
        },
        stages=stages if stages is not None else _stages_with_spec_checkpoint(),
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(
            auto_merge_low_risk=True,
            protected_paths=("AGENTS.md", "pyproject.toml", ".github/"),
            max_diff_lines=400,
        ),
    )


def _make_orchestrator(
    config: FactoryConfig,
    writer: FakeAgentRunner,
    builder: FakeAgentRunner,
    auditor: FakeAgentRunner,
    notifier: NotifierPort | None = None,
) -> tuple[SddPipelineOrchestrator, SqliteTaskStore]:
    store = SqliteTaskStore(config.db_path)
    store.initialize()
    worktrees = GitWorktreeManager(config.worktree_base_dir)
    registry = RunnerRegistry()
    registry.register("fake-writer", writer)
    registry.register("fake-builder", builder)
    registry.register("fake-auditor", auditor)
    checker = SubprocessChecker()
    return (
        SddPipelineOrchestrator(store, worktrees, registry, checker, notifier=notifier),
        store,
    )


def test_spec_checkpoint_feedback_loop_and_approve_to_completion(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(tmp_path)
    notifier = RecordingNotifier()

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, n: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=f"Spec draft #{n}",
            cost_usd=0.01,
        ),
    )

    def build_handler(req: RunRequest, n: int) -> RunResult:
        (req.workspace_dir / "feature.py").write_text("VALUE = 42\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built", cost_usd=0.02)

    builder = FakeAgentRunner("fake-builder", build_handler)
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda req, n: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="Looks good.\nVERDICT: APPROVED",
            cost_usd=0.01,
        ),
    )

    orch, store = _make_orchestrator(cfg, writer, builder, auditor, notifier=notifier)
    orch.enqueue_task(repo, "Static HTML landing", cfg, task_id="task-spec-cp")

    # First run pauses at spec checkpoint
    paused = orch.run_task("task-spec-cp", repo, cfg)
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    assert paused.current_stage == "spec"
    assert len(builder.calls) == 0
    assert notifier.events[-1].event_type == "task_awaiting_approval"

    # Human requests changes on spec
    requeued = orch.feedback_task("task-spec-cp", "Hazlo en HTML estático", config=cfg)
    assert requeued.status == TaskStatus.QUEUED
    assert requeued.current_stage == "spec"
    assert notifier.events[-1].event_type == "task_feedback"

    # Re-running spec injects human feedback and pauses again after spec
    paused_again = orch.run_task("task-spec-cp", repo, cfg)
    assert paused_again.status == TaskStatus.AWAITING_APPROVAL
    assert paused_again.current_stage == "spec"
    assert "Hazlo en HTML estático" in writer.calls[1].prompt

    # Human approves spec checkpoint -> queued at build
    approved = orch.approve_task("task-spec-cp", note="Spec LGTM", config=cfg)
    assert approved.status == TaskStatus.QUEUED
    assert approved.current_stage == "build"
    assert notifier.events[-1].event_type == "task_approved"

    # Resume executes build -> check -> code_audit -> consolidate -> risk_gate -> COMPLETED
    completed = orch.run_task("task-spec-cp", repo, cfg)
    assert completed.status == TaskStatus.COMPLETED
    assert len(builder.calls) == 1
    assert len(auditor.calls) == 1
    assert notifier.events[-1].event_type == "task_completed"
    assert store.get_task("task-spec-cp").status == TaskStatus.COMPLETED


def test_risk_gate_feedback_returns_to_build_same_worktree_and_final_approve(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    stages = tuple(
        PipelineStageConfig(
            id=s.id,
            kind=s.kind,
            enabled=s.enabled,
            role=s.role,
            skills=s.skills,
            commands=s.commands,
            read_only=s.read_only,
            on_failure_goto=s.on_failure_goto,
            on_escalate_goto=s.on_escalate_goto,
            max_retries=s.max_retries,
            require_approval=False,
        )
        for s in _stages_with_spec_checkpoint()
    )
    cfg = _make_config(tmp_path, stages=stages)
    notifier = RecordingNotifier()

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Spec/Consolidate"),
    )

    def build_handler(req: RunRequest, n: int) -> RunResult:
        # Touch protected AGENTS.md so risk_gate always stops in AWAITING_APPROVAL
        if n == 1:
            (req.workspace_dir / "AGENTS.md").write_text("# Policy v2\n", encoding="utf-8")
            (req.workspace_dir / "config_val.py").write_text("DEFAULT = 1\n", encoding="utf-8")
        else:
            (req.workspace_dir / "config_val.py").write_text("DEFAULT = 99\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=f"Build #{n}")

    builder = FakeAgentRunner("fake-builder", build_handler)
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda req, n: RunResult(
            status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"
        ),
    )

    orch, _ = _make_orchestrator(cfg, writer, builder, auditor, notifier=notifier)
    orch.enqueue_task(repo, "Adjust default value", cfg, task_id="task-rg-fb")

    awaiting = orch.run_task("task-rg-fb", repo, cfg, base_ref="main")
    assert awaiting.status == TaskStatus.AWAITING_APPROVAL
    assert awaiting.current_stage == "risk_gate"
    worktree_first = awaiting.worktree_path
    assert worktree_first is not None

    # Feedback on final risk_gate defaults to build
    requeued = orch.feedback_task("task-rg-fb", "Cambia el valor por defecto", config=cfg)
    assert requeued.status == TaskStatus.QUEUED
    assert requeued.current_stage == "build"

    awaiting_2 = orch.run_task("task-rg-fb", repo, cfg, base_ref="main")
    assert awaiting_2.status == TaskStatus.AWAITING_APPROVAL
    assert awaiting_2.current_stage == "risk_gate"
    assert awaiting_2.worktree_path == worktree_first
    assert "Cambia el valor por defecto" in builder.calls[1].prompt
    assert (Path(worktree_first) / "config_val.py").read_text(encoding="utf-8") == "DEFAULT = 99\n"

    completed = orch.approve_task("task-rg-fb", note="Ship it", config=cfg)
    assert completed.status == TaskStatus.COMPLETED
    assert notifier.events[-1].event_type == "task_approved"


def test_governance_validation_and_cancel_with_worktree_cleanup(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(tmp_path)

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Spec ok"),
    )
    builder = FakeAgentRunner(
        "fake-builder",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Build ok"),
    )
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"),
    )
    notifier = RecordingNotifier()
    orch, _ = _make_orchestrator(cfg, writer, builder, auditor, notifier=notifier)

    # Missing task
    with pytest.raises(LookupError):
        orch.approve_task("missing")
    with pytest.raises(LookupError):
        orch.feedback_task("missing", "fix")
    with pytest.raises(LookupError):
        orch.cancel_task("missing")

    # Queued task cannot be approved or receive feedback
    orch.enqueue_task(repo, "Queued task", cfg, task_id="t-q")
    with pytest.raises(InvalidStateTransitionError):
        orch.approve_task("t-q")
    with pytest.raises(InvalidStateTransitionError):
        orch.feedback_task("t-q", "fix")

    # Cancel queued task succeeds
    cancelled_q = orch.cancel_task("t-q", reason="No longer needed")
    assert cancelled_q.status == TaskStatus.CANCELLED
    assert notifier.events[-1].event_type == "task_cancelled"

    # Cannot cancel already cancelled task
    with pytest.raises(InvalidStateTransitionError):
        orch.cancel_task("t-q")

    # Task paused at spec checkpoint
    orch.enqueue_task(repo, "Awaiting task", cfg, task_id="t-aw")
    paused = orch.run_task("t-aw", repo, cfg)
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    assert paused.worktree_path is not None
    wt_dir = Path(paused.worktree_path)
    assert wt_dir.is_dir()

    # Empty feedback -> ValueError; unknown target_stage -> InvalidPipelineConfigError
    with pytest.raises(ValueError):
        orch.feedback_task("t-aw", "   ")
    with pytest.raises(InvalidPipelineConfigError):
        orch.feedback_task("t-aw", "Fix", target_stage="nonexistent", config=cfg)

    # Cancel with cleanup_worktree=True deletes the worktree directory
    cancelled_aw = orch.cancel_task("t-aw", reason="Abort", cleanup_worktree=True)
    assert cancelled_aw.status == TaskStatus.CANCELLED
    assert not wt_dir.exists()


def test_failing_notifier_does_not_abort_orchestrator_or_governance(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = _make_config(tmp_path)

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Spec ok"),
    )
    builder = FakeAgentRunner(
        "fake-builder",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Build ok"),
    )
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"),
    )

    orch, store = _make_orchestrator(cfg, writer, builder, auditor, notifier=FailingNotifier())
    orch.enqueue_task(repo, "Fault isolation test", cfg, task_id="t-fault")

    paused = orch.run_task("t-fault", repo, cfg)
    assert paused.status == TaskStatus.AWAITING_APPROVAL

    requeued = orch.feedback_task("t-fault", "Refine spec", config=cfg)
    assert requeued.status == TaskStatus.QUEUED

    paused2 = orch.run_task("t-fault", repo, cfg)
    assert paused2.status == TaskStatus.AWAITING_APPROVAL

    approved = orch.approve_task("t-fault", config=cfg)
    assert approved.status == TaskStatus.QUEUED

    completed = orch.run_task("t-fault", repo, cfg)
    assert completed.status == TaskStatus.COMPLETED
    assert store.get_task("t-fault").status == TaskStatus.COMPLETED

    orch.enqueue_task(repo, "Cancel fault isolation", cfg, task_id="t-fault-cancel")
    cancelled = orch.cancel_task("t-fault-cancel", reason="Stop")
    assert cancelled.status == TaskStatus.CANCELLED
