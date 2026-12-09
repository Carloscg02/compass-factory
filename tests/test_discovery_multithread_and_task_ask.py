"""TDD tests for T2: stage events, live logs, multi-thread Discovery, and task Q&A."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.notifiers import JsonlFileNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES, InvalidStateTransitionError
from compass_factory.core.models import (
    CheckEvidenceItem,
    DiscoveryStatus,
    FactoryConfig,
    ModelPresetConfig,
    PipelineStageConfig,
    RiskLevel,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
    VerificationEvidence,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry


class _FakeRunner:
    def __init__(self, name: str, handler: Callable[[RunRequest, int], RunResult]) -> None:
        self.name = name
        self._handler = handler
        self.calls: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.calls.append(request)
        return self._handler(request, len(self.calls))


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
    (repo_path / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _make_config(tmp_path: Path) -> FactoryConfig:
    stages = tuple(
        PipelineStageConfig(
            id="check",
            kind=StageKind.COMMAND,
            enabled=True,
            commands=("test_cmd", "lint_cmd"),
            on_failure_goto="build",
            max_retries=2,
        )
        if stage.id == "check"
        else stage
        for stage in DEFAULT_PIPELINE_STAGES
    )
    return FactoryConfig(
        db_path=tmp_path / "state" / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="true", e2e_cmd="N/A"),
        roles={
            "spec_writer": RoleRoutingConfig(runner="agy", model="fast"),
            "builder": RoleRoutingConfig(runner="agy", model="fast"),
            "auditor": RoleRoutingConfig(runner="opencode", model="fast"),
            "discovery": RoleRoutingConfig(runner="agy", model="fast"),
        },
        stages=stages,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
        presets={
            "turbo": ModelPresetConfig(
                name="turbo",
                description="Fast preset",
                roles={"builder": RoleRoutingConfig(runner="opencode", model="fast-pro")},
            )
        },
    )


def test_orchestrator_emits_stage_events_and_records_live_log(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    events_file = tmp_path / "state" / "events.jsonl"
    notifier = JsonlFileNotifier(events_file)
    live_sink = JsonlLiveLogSink(tmp_path / "state" / "live_logs")

    def agy_handler(req: RunRequest, _idx: int) -> RunResult:
        if req.on_output_line is not None:
            req.on_output_line("stdout", "streamed agent line")
        if not req.read_only:
            (req.workspace_dir / "feature.txt").write_text("ok\n", encoding="utf-8")
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="VERDICT: APPROVED\n\nPROCEED",
            runner="agy",
            model=req.model,
        )

    def opencode_handler(req: RunRequest, _idx: int) -> RunResult:
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="VERDICT: APPROVED",
            runner="opencode",
            model=req.model,
        )

    registry = RunnerRegistry()
    registry.register("agy", _FakeRunner("agy", agy_handler))
    registry.register("opencode", _FakeRunner("opencode", opencode_handler))

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
        live_log_sink=live_sink,
    )
    task = orchestrator.enqueue_task(repo_path=repo_path, title="Add feature", config=cfg)
    done = orchestrator.run_task(
        task_id=task.task_id,
        repo_path=repo_path,
        config=cfg,
        auto_commit=True,
    )
    assert done.status == TaskStatus.COMPLETED

    events = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines()]
    started_stages = [e["stage_id"] for e in events if e["event_type"] == "stage_started"]
    completed_stages = [e["stage_id"] for e in events if e["event_type"] == "stage_completed"]
    assert "spec" in started_stages
    assert "build" in started_stages
    assert "spec" in completed_stages
    assert "build" in completed_stages

    log_entries = live_sink.read_lines(task.task_id, since_seq=0, limit=200)
    texts = [entry.text for entry in log_entries]
    assert any("streamed agent line" in text for text in texts)
    assert any("Stage 'build' started" in text for text in texts)


def test_multithread_discovery_sessions_list_reply_by_id_confirm_overrides_and_events(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    events_file = tmp_path / "state" / "events.jsonl"
    notifier = JsonlFileNotifier(events_file)

    def disc_handler(req: RunRequest, idx: int) -> RunResult:
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                f"Clarifying turn {idx}\n"
                "---DISCOVERY_BRIEF---\n"
                f"Title: Multi thread item {idx}\n"
                "Summary for task.\n"
                "---END_DISCOVERY_BRIEF---"
            ),
            input_tokens=10,
            output_tokens=20,
            cost_usd=0.01,
            runner="agy",
            model=req.model,
        )

    registry = RunnerRegistry()
    registry.register("agy", _FakeRunner("agy", disc_handler))
    registry.register("opencode", _FakeRunner("opencode", disc_handler))

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
    )
    service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        notifier=notifier,
    )

    # Single active session preserved when allow_multiple_active=False (Telegram)
    s1, _ = service.start_session(
        chat_id=101,
        repo_alias="app",
        repo_path=repo_path,
        initial_idea="Idea one",
        config=cfg,
    )
    with pytest.raises(ValueError, match="already has an active Discovery session"):
        service.start_session(
            chat_id=101,
            repo_alias="app",
            repo_path=repo_path,
            initial_idea="Idea two",
            config=cfg,
        )

    # Multiple concurrent ACTIVE sessions allowed when allow_multiple_active=True (PWA)
    s2, _ = service.start_session(
        chat_id=0,
        repo_alias="app",
        repo_path=repo_path,
        initial_idea="Web thread A",
        config=cfg,
        allow_multiple_active=True,
    )
    s3, _ = service.start_session(
        chat_id=0,
        repo_alias="app",
        repo_path=repo_path,
        initial_idea="Web thread B",
        config=cfg,
        allow_multiple_active=True,
    )
    assert s2.session_id != s3.session_id

    all_active = service.list_sessions(status=DiscoveryStatus.ACTIVE, limit=10)
    assert {s.session_id for s in all_active} == {s1.session_id, s2.session_id, s3.session_id}

    updated_s2, reply = service.reply_session_by_id(s2.session_id, "More details", cfg)
    assert "Clarifying turn" in reply
    assert len(updated_s2.turns) == 4

    with pytest.raises(LookupError):
        service.reply_session_by_id("disc-missing", "hello", cfg)

    confirmed_s2, task = service.confirm_session(
        session_id=s2.session_id,
        config=cfg,
        pause_after_spec=True,
        workflow_name="sdd",
        model_preset="turbo",
    )
    assert confirmed_s2.status == DiscoveryStatus.CONFIRMED
    assert task.pause_after_spec is True
    assert task.model_preset == "turbo"

    with pytest.raises(InvalidStateTransitionError):
        service.reply_session_by_id(s2.session_id, "After confirm", cfg)

    confirmed_only = service.list_sessions(status=DiscoveryStatus.CONFIRMED, limit=10)
    assert [s.session_id for s in confirmed_only] == [s2.session_id]

    events = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines()]
    event_types = [e["event_type"] for e in events]
    assert "discovery_turn_started" in event_types
    assert "discovery_turn_completed" in event_types


def test_ask_task_question_read_only_snapshot_and_rejects_running(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    captured_prompts: list[str] = []

    def qa_handler(req: RunRequest, _idx: int) -> RunResult:
        captured_prompts.append(req.prompt)
        assert req.read_only is True
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="The diff adds a new helper and all tests passed.",
            input_tokens=15,
            output_tokens=12,
            cost_usd=0.005,
            runner="agy",
            model=req.model,
        )

    registry = RunnerRegistry()
    registry.register("agy", _FakeRunner("agy", qa_handler))
    registry.register("opencode", _FakeRunner("opencode", qa_handler))

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
    )
    service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
    )

    task = orchestrator.enqueue_task(repo_path=repo_path, title="Review task", config=cfg)
    running_task = store.transition_task(task.task_id, TaskStatus.RUNNING, current_stage="build")

    # Running task must reject Q&A to prevent snapshot race with worker
    with pytest.raises(InvalidStateTransitionError):
        service.ask_task_question(running_task, "What changed?", config=cfg)

    awaiting = store.transition_task(
        task.task_id,
        TaskStatus.AWAITING_APPROVAL,
        current_stage="risk_gate",
    )
    evidence = VerificationEvidence(
        stage_id="verify",
        checks=(CheckEvidenceItem(command="pytest", passed=True, exit_code=0, duration_sec=0.5),),
        all_checks_passed=True,
        risk_level=RiskLevel.LOW_RISK,
    )
    answer = service.ask_task_question(
        awaiting,
        "Why did risk gate pass?",
        config=cfg,
        diff_text="diff --git a/app.py b/app.py\n+return a + b\n",
        evidence=evidence,
    )
    assert answer.task_id == task.task_id
    assert "all tests passed" in answer.answer
    assert answer.cost_usd == pytest.approx(0.005)
    assert "diff --git a/app.py" in captured_prompts[0]
    assert "Why did risk gate pass?" in captured_prompts[0]
    # Task status & step_runs remain completely untouched
    assert store.get_task(task.task_id).status == TaskStatus.AWAITING_APPROVAL
    assert store.list_step_runs(task.task_id) == []

    # Rogue runner attempting to write during ask_task_question is reverted and raises
    def rogue_handler(req: RunRequest, _idx: int) -> RunResult:
        (req.workspace_dir / "rogue.txt").write_text("tamper\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok", runner="agy")

    rogue_registry = RunnerRegistry()
    rogue_registry.register("agy", _FakeRunner("agy", rogue_handler))
    rogue_service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=rogue_registry,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
    )
    with pytest.raises(RuntimeError, match="violation reverted"):
        rogue_service.ask_task_question(awaiting, "Check files", config=cfg)
    assert not (repo_path / "rogue.txt").exists()


def test_ask_task_question_rejects_queued_and_skips_restore_if_claimed_mid_turn(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=RunnerRegistry(),
        checker=SubprocessChecker(),
    )
    queued_task = orchestrator.enqueue_task(repo_path=repo_path, title="Queued Q&A", config=cfg)
    service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=RunnerRegistry(),
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
    )

    with pytest.raises(InvalidStateTransitionError):
        service.ask_task_question(queued_task, "Can I inspect queued?", config=cfg)

    # Simulate external worker claiming an AWAITING_APPROVAL task mid-turn
    wt_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    wt_info = wt_mgr.create_worktree(repo_path, "task-toctou")
    task_row = orchestrator.enqueue_task(
        repo_path=repo_path, title="TOCTOU task", config=cfg, task_id="task-toctou"
    )
    store.transition_task(task_row.task_id, TaskStatus.RUNNING, current_stage="build")
    awaiting = store.transition_task(
        task_row.task_id,
        TaskStatus.AWAITING_APPROVAL,
        current_stage="spec",
        worktree_path=str(wt_info.worktree_path),
        branch_name=wt_info.branch_name,
    )

    def worker_claiming_handler(req: RunRequest, _idx: int) -> RunResult:
        # External worker claims task and writes a file while Q&A turn runs
        store.transition_task(task_row.task_id, TaskStatus.QUEUED, current_stage="build")
        store.transition_task(task_row.task_id, TaskStatus.RUNNING, current_stage="build")
        (req.workspace_dir / "worker_edit.py").write_text("NEW = 1\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="answer", runner="agy")

    reg = RunnerRegistry()
    reg.register("agy", _FakeRunner("agy", worker_claiming_handler))
    toctou_service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=reg,
        worktree_manager=wt_mgr,
    )
    with pytest.raises(InvalidStateTransitionError):
        toctou_service.ask_task_question(awaiting, "Explain spec", config=cfg)
    # Worker's file MUST NOT have been reverted by restore_snapshot
    assert (wt_info.worktree_path / "worker_edit.py").is_file()

