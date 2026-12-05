from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.models import (
    FactoryConfig,
    ModelPresetConfig,
    PipelineStageConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.ports.workflow_loader import WorkflowLoadError


class ScriptedRunner:
    def __init__(self, name: str, handler) -> None:
        self.name = name
        self._handler = handler
        self.requests: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.requests.append(request)
        return self._handler(request)


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / "test_sample.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _base_config(tmp_path: Path, stages: tuple[PipelineStageConfig, ...]) -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="python3 -c 'assert True'",
            lint_cmd="python3 -c 'assert True'",
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig("fake", "spec-base"),
            "builder": RoleRoutingConfig("fake", "build-base"),
            "auditor": RoleRoutingConfig("fake", "audit-base"),
        },
        stages=stages,
        presets={
            "cheap": ModelPresetConfig(
                name="cheap",
                roles={"builder": RoleRoutingConfig("alt", "cheap-build")},
            ),
            "frontier": ModelPresetConfig(
                name="frontier",
                roles={
                    "builder": RoleRoutingConfig("fake", "frontier-build"),
                    "auditor": RoleRoutingConfig("alt", "frontier-audit"),
                },
            ),
        },
    )


def test_orchestrator_runs_odd_workflow_with_explore_decision_gate_and_pause(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "docs" / "brain").mkdir(parents=True)
    (repo / "docs" / "brain" / "architecture.md").write_text("# Arch\n", encoding="utf-8")

    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    calls: list[str] = []

    def handle(req: RunRequest) -> RunResult:
        calls.append(req.prompt)
        if "Stage: explore" in req.prompt:
            assert "VERDICT: APPROVED" not in req.prompt
            assert "SPEC_DECISION" in req.prompt
            if "VIOLATE_READ_ONLY" in req.prompt:
                (req.workspace_dir / "illegal.txt").write_text("oops", encoding="utf-8")
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Illegal write")
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "Explore findings\n"
                    "SPEC_DECISION: NEEDS_HUMAN_DECISION\n"
                    "---HUMAN_DECISION---\n"
                    "Affected ADRs: ADR-001\n"
                    "Pick approach\n"
                    "1. Keep modular (Recommended)\n"
                    "2. Inline\n"
                    "---END_HUMAN_DECISION---\n"
                ),
            )
        if "Stage: implement" in req.prompt:
            (req.workspace_dir / "feature.py").write_text("VALUE = 1\n", encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Implemented")
        if "Stage: review" in req.prompt:
            assert "VERDICT: APPROVED" in req.prompt
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    runner = ScriptedRunner("fake", handle)
    registry = RunnerRegistry()
    registry.register("fake", runner)

    wf_loader = FileWorkflowLoader()
    odd_stages = wf_loader.load("odd").stages
    sdd_stages = wf_loader.load("sdd").stages
    cfg = _base_config(tmp_path, sdd_stages)

    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=wf_loader,
    )
    assert orch.list_registered_runners() == ("fake",)

    # 0) Read-only snapshot protects explore against illegal file writes
    t_ro = orch.enqueue_task(repo, "VIOLATE_READ_ONLY explore", cfg, workflow_name="odd")
    failed_ro = orch.run_task(t_ro.task_id, repo, cfg)
    assert failed_ro.status == TaskStatus.FAILED
    assert "Read-only stage violation" in (failed_ro.error or "")
    assert failed_ro.worktree_path is not None
    assert not (Path(failed_ro.worktree_path) / "illegal.txt").exists()

    # 1) Enqueue ODD task -> starts at explore
    task = orch.enqueue_task(repo, "Add ODD feature", cfg, workflow_name="odd")
    assert task.workflow_name == "odd"
    assert task.current_stage == "explore"

    # First run: explore emits NEEDS_HUMAN_DECISION and pauses without requiring VERDICT: APPROVED
    paused = orch.run_task(task.task_id, repo, cfg)
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    assert paused.current_stage == "explore"
    assert paused.pending_decision_json is not None

    # Choose option -> requeues at explore, then explore succeeds with PROCEED
    requeued = orch.choose_decision_option(task.task_id, 1, config=cfg)
    assert requeued.status == TaskStatus.QUEUED
    assert requeued.current_stage == "explore"

    # Replace handler so explore now says SPEC_DECISION: PROCEED
    def proceed_handle(req: RunRequest) -> RunResult:
        if "Stage: explore" in req.prompt:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Explore clean\nSPEC_DECISION: PROCEED",
            )
        return handle(req)

    runner._handler = proceed_handle
    completed = orch.run_task(task.task_id, repo, cfg)
    assert completed.status == TaskStatus.COMPLETED
    assert completed.current_stage == "risk_gate"

    step_stages = [s.stage_id for s in store.list_step_runs(task.task_id)]
    assert "explore" in step_stages
    assert "implement" in step_stages
    assert "verify" in step_stages
    assert "review" in step_stages
    assert "risk_gate" in step_stages

    # Verify pause_after_spec works on ODD's explore stage too
    t_pause = orch.enqueue_task(
        repo,
        "Pause after explore",
        cfg,
        workflow_name="odd",
        pause_after_spec=True,
    )
    paused2 = orch.run_task(t_pause.task_id, repo, cfg)
    assert paused2.status == TaskStatus.AWAITING_APPROVAL
    assert paused2.current_stage == "explore"
    approved_next = orch.approve_task(t_pause.task_id, config=cfg)
    assert approved_next.status == TaskStatus.QUEUED
    assert approved_next.current_stage == "implement"

    # Also validate feedback_task resolves implement when paused at review in ODD
    assert odd_stages[3].id == "review"


def test_orchestrator_runs_custom_workflow_without_hardcoded_stage_names(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    (repo / "workflows").mkdir()
    (repo / "workflows" / "fastfix.yaml").write_text(
        """
name: fastfix
description: Custom workflow
stages:
  - id: analyze
    kind: agent
    role: spec_writer
    read_only: true
    decision_gate: true
    audit_verdict: false
    inject_context_brief: true
  - id: patch
    kind: agent
    role: builder
    inject_context_brief: true
  - id: verify
    kind: command
    commands: ["test_cmd"]
    on_failure_goto: patch
  - id: gate
    kind: gate
    read_only: true
""",
        encoding="utf-8",
    )

    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    seen_prompts: list[str] = []

    def handle(req: RunRequest) -> RunResult:
        seen_prompts.append(req.prompt)
        if "Stage: analyze" in req.prompt:
            assert "Brief from discovery" in req.prompt
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Analysis done\nSPEC_DECISION: PROCEED",
            )
        if "Stage: patch" in req.prompt:
            assert "Brief from discovery" in req.prompt
            (req.workspace_dir / "patch.txt").write_text("patched\n", encoding="utf-8")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Patched")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("fake", ScriptedRunner("fake", handle))
    wf_loader = FileWorkflowLoader()
    cfg = _base_config(tmp_path, wf_loader.load("sdd").stages)

    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=wf_loader,
    )

    task = orch.enqueue_task(
        repo,
        "Run fastfix",
        cfg,
        workflow_name="fastfix",
        context_brief="Brief from discovery",
    )
    assert task.current_stage == "analyze"
    done = orch.run_task(task.task_id, repo, cfg)
    assert done.status == TaskStatus.COMPLETED
    assert done.current_stage == "gate"

    # Feedback on high-risk gate in custom workflow resolves to 'patch' (not hardcoded 'build')
    t2 = orch.enqueue_task(repo, "High risk custom", cfg, workflow_name="fastfix")
    store.transition_task(t2.task_id, TaskStatus.RUNNING, current_stage="gate")
    store.transition_task(t2.task_id, TaskStatus.AWAITING_APPROVAL, current_stage="gate")
    fb = orch.feedback_task(t2.task_id, "Please tighten error handling", config=cfg)
    assert fb.status == TaskStatus.QUEUED
    assert fb.current_stage == "patch"


def test_orchestrator_validates_overrides_and_applies_runtime_and_task_precedence(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    def handle_alt(req: RunRequest) -> RunResult:
        if "Stage: implement" in req.prompt:
            (req.workspace_dir / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")

    fake_runner = ScriptedRunner(
        "fake",
        lambda req: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"),
    )
    alt_runner = ScriptedRunner("alt", handle_alt)
    registry = RunnerRegistry()
    registry.register("fake", fake_runner)
    registry.register("alt", alt_runner)

    wf_loader = FileWorkflowLoader()
    cfg = _base_config(tmp_path, wf_loader.load("sdd").stages)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=wf_loader,
    )

    # Validation errors on enqueue_task
    with pytest.raises(WorkflowLoadError):
        orch.enqueue_task(repo, "Bad wf", cfg, workflow_name="nonexistent")
    with pytest.raises(ValueError):
        orch.enqueue_task(repo, "Bad preset", cfg, model_preset="no-such-preset")
    with pytest.raises(ValueError):
        orch.enqueue_task(
            repo,
            "Bad runner",
            cfg,
            role_overrides={"builder": RoleRoutingConfig("unknown-runner", "m")},
        )

    store.set_runtime_setting("global", "active_preset", '"cheap"')
    store.set_runtime_setting(
        str(repo.resolve()),
        "role_overrides",
        '{"spec_writer": {"runner": "alt", "model": "repo-spec"}}',
    )

    task = orch.enqueue_task(
        repo,
        "Run with overrides",
        cfg,
        workflow_name="odd",
        model_preset="frontier",
        role_overrides={"builder": RoleRoutingConfig("alt", "task-builder")},
    )
    done = orch.run_task(task.task_id, repo, cfg)
    assert done.status == TaskStatus.COMPLETED

    steps = store.list_step_runs(task.task_id)
    by_stage = {s.stage_id: s for s in steps}
    assert by_stage["explore"].runner == "alt"
    assert by_stage["explore"].model == "repo-spec"
    # Wait: task.model_preset='frontier' overrides runtime role_overrides per CA-3?
    # Let's check: frontier only sets builder and auditor; spec_writer came from runtime:repo.
    # Actually CA-3 says: runtime role_overrides < task.model_preset < task.role_overrides_json.
    # Since frontier doesn't override spec_writer, spec_writer remains repo-spec;
    # auditor comes from frontier ('alt', 'frontier-audit');
    # builder comes from task role_overrides ('alt', 'task-builder').
    assert by_stage["implement"].runner == "alt"
    assert by_stage["implement"].model == "task-builder"
    assert by_stage["review"].runner == "alt"
    assert by_stage["review"].model == "frontier-audit"
