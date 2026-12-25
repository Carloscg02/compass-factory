"""TDD integration tests for Semantic / ADR Decision Gate in SddPipelineOrchestrator."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.notifiers import JsonlFileNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.decision_gate import deserialize_human_decision
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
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
    """In-memory NotifierPort capturing emitted NotificationEvent objects."""

    def __init__(self) -> None:
        self.events: list[NotificationEvent] = []

    def notify(self, event: NotificationEvent) -> None:
        self.events.append(event)


def _init_git_repo_with_adrs(repo_path: Path) -> None:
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
    (repo_path / "docs" / "brain" / "decisions").mkdir(parents=True, exist_ok=True)
    (repo_path / "docs" / "brain" / "decisions" / "index.md").write_text(
        "# ADRs\n- ADR-0001: Hexagonal architecture and SQLite WAL.\n",
        encoding="utf-8",
    )
    (repo_path / "docs" / "brain" / "architecture.md").write_text(
        "# Architecture\nPure domain in core/, zero I/O.\n",
        encoding="utf-8",
    )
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


def _default_stages_with_local_check() -> tuple[PipelineStageConfig, ...]:
    patched: list[PipelineStageConfig] = []
    for stage in DEFAULT_PIPELINE_STAGES:
        if stage.id == "check":
            patched.append(
                PipelineStageConfig(
                    id="check",
                    kind=StageKind.COMMAND,
                    enabled=True,
                    commands=("test_cmd", "lint_cmd"),
                    on_failure_goto="build",
                    max_retries=stage.max_retries,
                )
            )
        else:
            patched.append(stage)
    return tuple(patched)


def _make_config(tmp_path: Path) -> FactoryConfig:
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd=f'"{sys.executable}" -c "import app; assert app.add(1, 2) == 3"',
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={
            "spec_writer": RoleRoutingConfig(runner="fake-writer", model="model-a"),
            "builder": RoleRoutingConfig(runner="fake-builder", model="model-a"),
            "auditor": RoleRoutingConfig(runner="fake-auditor", model="model-b"),
        },
        stages=_default_stages_with_local_check(),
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
    notifier: RecordingNotifier,
) -> tuple[SddPipelineOrchestrator, SqliteTaskStore]:
    store = SqliteTaskStore(config.db_path)
    store.initialize()
    registry = RunnerRegistry()
    registry.register("fake-writer", writer)
    registry.register("fake-builder", builder)
    registry.register("fake-auditor", auditor)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(config.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
    )
    return orchestrator, store


def test_spec_proceed_continues_to_build_and_injects_adr_context(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo_with_adrs(repo)
    config = _make_config(tmp_path)
    notifier = RecordingNotifier()

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, _: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="Routine spec.\nSPEC_DECISION: PROCEED",
        ),
    )
    builder = FakeAgentRunner(
        "fake-builder",
        lambda req, _: (
            (req.workspace_dir / "app.py").write_text(
                "def add(a: int, b: int) -> int:\n    return a + b\n",
                encoding="utf-8",
            ),
            RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built"),
        )[-1],
    )
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda _req, _: RunResult(
            status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"
        ),
    )

    orchestrator, store = _make_orchestrator(config, writer, builder, auditor, notifier)
    task = orchestrator.enqueue_task(
        repo,
        "Add minor helper",
        config,
        task_id="task-proceed",
        context_brief="Already decided: keep SQLite.",
    )
    completed = orchestrator.run_task("task-proceed", repo, config)
    assert completed.status == TaskStatus.COMPLETED
    assert completed.pending_decision_json is None
    assert len(writer.calls) == 2
    assert "ADR-0001" in writer.calls[0].prompt
    assert "SPEC_DECISION: PROCEED" in writer.calls[0].prompt
    assert "Discovery Brief" in writer.calls[0].prompt
    assert len(builder.calls) == 1
    assert store.get_task(task.task_id) is not None


def test_spec_needs_human_decision_pauses_before_build_and_choose_option_completes(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo_with_adrs(repo)
    config = _make_config(tmp_path)
    notifier = RecordingNotifier()

    def writer_handler(req: RunRequest, call_num: int) -> RunResult:
        if call_num == 1:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output=(
                    "SPEC_DECISION: NEEDS_HUMAN_DECISION\n"
                    "---HUMAN_DECISION---\n"
                    "Affected ADRs: ADR-0001\n"
                    "Summary: Should we introduce Redis or keep SQLite WAL for caching?\n"
                    "1. Keep SQLite WAL only (Recommended)\n"
                    "2. Add Redis as external dependency\n"
                    "3. Defer caching\n"
                    "---END_HUMAN_DECISION---"
                ),
            )
        if call_num == 2:
            assert (
                "Human decision selected (Option 2): Add Redis as external dependency"
                in req.prompt
            )
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="Updated spec with Option 2.\nSPEC_DECISION: PROCEED",
            )
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Consolidated")

    writer = FakeAgentRunner("fake-writer", writer_handler)
    builder = FakeAgentRunner(
        "fake-builder",
        lambda _req, _: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built"),
    )
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda _req, _: RunResult(
            status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"
        ),
    )

    orchestrator, store = _make_orchestrator(config, writer, builder, auditor, notifier)
    orchestrator.enqueue_task(repo, "Add caching layer", config, task_id="task-decide")

    paused = orchestrator.run_task("task-decide", repo, config)
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    assert paused.current_stage == "spec"
    assert paused.pending_decision_json is not None
    assert len(builder.calls) == 0  # Zero tokens spent on build before human decision!

    decision = deserialize_human_decision(paused.pending_decision_json)
    assert decision.affected_adrs == ("ADR-0001",)
    assert len(decision.options) == 3

    steps = store.list_step_runs("task-decide")
    assert any(
        step.runner == "semantic_decision_gate" and step.status == "awaiting_decision"
        for step in steps
    )

    awaiting_events = [e for e in notifier.events if e.event_type == "task_awaiting_approval"]
    assert len(awaiting_events) == 1
    assert awaiting_events[0].decision_options == decision.options
    assert "ADR-0001" in awaiting_events[0].message

    with pytest.raises(ValueError):
        orchestrator.choose_decision_option("task-decide", 4, config=config)

    queued = orchestrator.choose_decision_option("task-decide", 2, config=config)
    assert queued.status == TaskStatus.QUEUED
    assert queued.current_stage == "spec"
    assert queued.pending_decision_json is None

    completed = orchestrator.run_task("task-decide", repo, config)
    assert completed.status == TaskStatus.COMPLETED
    assert completed.pending_decision_json is None
    assert len(writer.calls) == 3
    assert len(builder.calls) == 1


def test_approve_task_on_pending_decision_advances_to_build_and_clears_pending(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo_with_adrs(repo)
    config = _make_config(tmp_path)
    notifier = RecordingNotifier()

    writer = FakeAgentRunner(
        "fake-writer",
        lambda _req, _: RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output=(
                "SPEC_DECISION: NEEDS_HUMAN_DECISION\n"
                "---HUMAN_DECISION---\n"
                "Summary: Confirm recommended approach.\n"
                "1. Recommended SQLite approach\n"
                "2. Alternative\n"
                "---END_HUMAN_DECISION---"
            ),
        ),
    )
    builder = FakeAgentRunner(
        "fake-builder",
        lambda _req, _: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built"),
    )
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda _req, _: RunResult(
            status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"
        ),
    )

    orchestrator, store = _make_orchestrator(config, writer, builder, auditor, notifier)
    orchestrator.enqueue_task(repo, "Confirm recommendation", config, task_id="task-approve-rec")
    paused = orchestrator.run_task("task-approve-rec", repo, config)
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    assert paused.pending_decision_json is not None

    approved = orchestrator.approve_task("task-approve-rec", config=config)
    assert approved.status == TaskStatus.QUEUED
    assert approved.current_stage == "build"
    assert approved.pending_decision_json is None

    completed = orchestrator.run_task("task-approve-rec", repo, config)
    assert completed.status == TaskStatus.COMPLETED
    spec_calls = [call for call in writer.calls if "Stage: spec" in call.prompt]
    assert len(spec_calls) == 1  # spec was not re-run
    assert len(writer.calls) == 2  # spec + consolidate
    assert len(builder.calls) == 1

    # Also ensure JsonlFileNotifier can serialize events with decision_options
    jsonl = tmp_path / "events.jsonl"
    JsonlFileNotifier(jsonl).notify(notifier.events[0])
    assert jsonl.is_file()


def test_unexplained_decision_pauses_before_build_and_resumes_after_a_restart(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo_with_adrs(repo)
    config = _make_config(tmp_path)

    def writer_handler(req: RunRequest, call_num: int) -> RunResult:
        output = "SPEC_DECISION: PROCEED"
        if call_num == 1:
            output = "¿Exportamos en CSV o en JSON?\n\nSPEC_DECISION: NEEDS_HUMAN_DECISION"
        elif call_num == 2:
            assert "Exporta en CSV" in req.prompt
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output=output)

    writer = FakeAgentRunner("fake-writer", writer_handler)
    builder = FakeAgentRunner(
        "fake-builder",
        lambda _req, _: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built"),
    )
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda _req, _: RunResult(
            status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"
        ),
    )
    agents = (config, writer, builder, auditor, RecordingNotifier())
    orchestrator, _ = _make_orchestrator(*agents)
    orchestrator.enqueue_task(repo, "Exportar ventas", config, task_id="task-vague")
    paused = orchestrator.run_task("task-vague", repo, config)
    assert paused.status == TaskStatus.AWAITING_APPROVAL
    assert builder.calls == []

    restarted, store = _make_orchestrator(*agents)
    question = deserialize_human_decision(store.get_task("task-vague").pending_decision_json)
    assert "¿Exportamos en CSV o en JSON?" in question.summary and question.options == ()
    with pytest.raises(ValueError):
        restarted.approve_task("task-vague", config=config)
    restarted.approve_task("task-vague", "Exporta en CSV", config=config)
    assert restarted.run_task("task-vague", repo, config).status == TaskStatus.COMPLETED
    assert len(builder.calls) == 1
