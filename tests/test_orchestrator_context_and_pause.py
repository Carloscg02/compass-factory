"""TDD tests for SddPipelineOrchestrator context_brief injection & pause_after_spec (Seam 2)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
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
    TaskRecord,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator, build_stage_prompt
from compass_factory.core.registry import RunnerRegistry


class _FakeRunner:
    def __init__(self, name: str, calls: list[tuple[str, str]]) -> None:
        self.name = name
        self._calls = calls

    def run(self, request: RunRequest) -> RunResult:
        self._calls.append((self.name, request.prompt))
        if self.name == "spec-runner":
            (request.workspace_dir / "SPEC_NOTES.md").write_text(
                "# Spec Notes\nAgreed design.\n",
                encoding="utf-8",
            )
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Spec drafted.",
                runner=self.name,
                model=request.model,
            )
        if self.name == "build-runner":
            (request.workspace_dir / "app.py").write_text(
                "def add(a: int, b: int) -> int:\n    return a + b\n\n"
                "def mul(a: int, b: int) -> int:\n    return a * b\n",
                encoding="utf-8",
            )
            (request.workspace_dir / "test_app.py").write_text(
                "from app import add, mul\n\n"
                "def test_add() -> None:\n    assert add(1, 2) == 3\n\n"
                "def test_mul() -> None:\n    assert mul(2, 3) == 6\n",
                encoding="utf-8",
            )
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Implemented mul.",
                runner=self.name,
                model=request.model,
            )
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="VERDICT: APPROVED",
            runner=self.name,
            model=request.model,
        )


class _RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[NotificationEvent] = []

    def notify(self, event: NotificationEvent) -> None:
        self.events.append(event)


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
    (repo_path / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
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


def _make_config(tmp_path: Path) -> FactoryConfig:
    stages = (
        PipelineStageConfig(
            id="spec",
            kind=StageKind.AGENT,
            role="spec_writer",
            require_approval=False,
        ),
        PipelineStageConfig(
            id="build",
            kind=StageKind.AGENT,
            role="builder",
        ),
        PipelineStageConfig(
            id="verify",
            kind=StageKind.COMMAND,
            commands=("test_cmd",),
            on_failure_goto="build",
        ),
        PipelineStageConfig(
            id="risk_gate",
            kind=StageKind.GATE,
        ),
    )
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
            "spec_writer": RoleRoutingConfig(runner="spec-runner", model="model-s"),
            "builder": RoleRoutingConfig(runner="build-runner", model="model-b"),
        },
        stages=stages,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
    )


def test_build_stage_prompt_injects_context_brief_for_spec_and_build_only() -> None:
    brief = "Use HMAC-SHA256 signatures and keep endpoints backward compatible."
    task_with_brief = TaskRecord(
        task_id="t-1",
        repo_path="/repos/demo",
        title="Add webhook auth",
        status=TaskStatus.RUNNING,
        current_stage="spec",
        paused_from_stage=None,
        retry_after=None,
        worktree_path=None,
        branch_name=None,
        error=None,
        total_input_tokens=0,
        total_output_tokens=0,
        total_cached_tokens=0,
        total_cost_usd=0.0,
        created_at="2026-11-30T10:00:00+00:00",
        updated_at="2026-11-30T10:00:00+00:00",
        context_brief=brief,
        pause_after_spec=True,
    )
    task_empty_brief = TaskRecord(
        task_id="t-2",
        repo_path="/repos/demo",
        title="Add webhook auth",
        status=TaskStatus.RUNNING,
        current_stage="spec",
        paused_from_stage=None,
        retry_after=None,
        worktree_path=None,
        branch_name=None,
        error=None,
        total_input_tokens=0,
        total_output_tokens=0,
        total_cached_tokens=0,
        total_cost_usd=0.0,
        created_at="2026-11-30T10:00:00+00:00",
        updated_at="2026-11-30T10:00:00+00:00",
        context_brief="   ",
    )
    task_none_brief = TaskRecord(
        task_id="t-3",
        repo_path="/repos/demo",
        title="Add webhook auth",
        status=TaskStatus.RUNNING,
        current_stage="spec",
        paused_from_stage=None,
        retry_after=None,
        worktree_path=None,
        branch_name=None,
        error=None,
        total_input_tokens=0,
        total_output_tokens=0,
        total_cached_tokens=0,
        total_cost_usd=0.0,
        created_at="2026-11-30T10:00:00+00:00",
        updated_at="2026-11-30T10:00:00+00:00",
        context_brief=None,
    )

    spec_stage = PipelineStageConfig(id="spec", kind=StageKind.AGENT, role="spec_writer")
    build_stage = PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder")
    audit_stage = PipelineStageConfig(
        id="code_audit", kind=StageKind.AGENT, role="auditor", read_only=True
    )

    spec_prompt = build_stage_prompt(spec_stage, task_with_brief)
    build_prompt = build_stage_prompt(build_stage, task_with_brief)
    audit_prompt = build_stage_prompt(audit_stage, task_with_brief)

    assert f"Agreed Pre-Spec Discovery Brief:\n{brief}" in spec_prompt
    assert f"Agreed Pre-Spec Discovery Brief:\n{brief}" in build_prompt
    assert "Agreed Pre-Spec Discovery Brief:" not in audit_prompt

    assert "Agreed Pre-Spec Discovery Brief:" not in build_stage_prompt(
        spec_stage, task_empty_brief
    )
    assert "Agreed Pre-Spec Discovery Brief:" not in build_stage_prompt(
        spec_stage, task_none_brief
    )


def test_orchestrator_enqueue_persists_brief_and_pauses_after_spec_then_resumes(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    config = _make_config(tmp_path)

    store = SqliteTaskStore(config.db_path)
    store.initialize()
    calls: list[tuple[str, str]] = []
    registry = RunnerRegistry()
    registry.register("spec-runner", _FakeRunner("spec-runner", calls))
    registry.register("build-runner", _FakeRunner("build-runner", calls))
    notifier = _RecordingNotifier()

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
    )

    brief = "Implement mul(a, b) in app.py with unit tests."
    queued = orchestrator.enqueue_task(
        repo_path=repo_path,
        title="Add multiply helper",
        config=config,
        task_id="task-pause-01",
        context_brief=brief,
        pause_after_spec=True,
    )
    assert queued.context_brief == brief
    assert queued.pause_after_spec is True

    paused = orchestrator.run_task("task-pause-01", repo_path, config)
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    assert paused.current_stage == "spec"
    assert any(ev.event_type == "task_awaiting_approval" for ev in notifier.events)

    # Only spec-runner should have executed so far, with the discovery brief injected.
    assert [runner for runner, _ in calls] == ["spec-runner"]
    assert f"Agreed Pre-Spec Discovery Brief:\n{brief}" in calls[0][1]

    approved = orchestrator.approve_task("task-pause-01", note="Looks good", config=config)
    assert approved.status == TaskStatus.QUEUED
    assert approved.current_stage == "build"

    completed = orchestrator.run_task("task-pause-01", repo_path, config)
    assert completed.status == TaskStatus.COMPLETED
    assert [runner for runner, _ in calls] == ["spec-runner", "build-runner"]
    assert f"Agreed Pre-Spec Discovery Brief:\n{brief}" in calls[1][1]

    # When pause_after_spec=False and spec.require_approval=False, no pause occurs.
    calls.clear()
    orchestrator.enqueue_task(
        repo_path=repo_path,
        title="No pause task",
        config=config,
        task_id="task-nopause-02",
        context_brief=brief,
        pause_after_spec=False,
    )
    direct = orchestrator.run_task("task-nopause-02", repo_path, config)
    assert direct.status == TaskStatus.COMPLETED
    assert [runner for runner, _ in calls] == ["spec-runner", "build-runner"]
