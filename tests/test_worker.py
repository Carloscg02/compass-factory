"""TDD tests for FactoryWorker multi-repo queue execution, recovery, and graceful stop."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from compass_factory.adapters.config_loader import load_factory_config
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.models import (
    BudgetConfig,
    RunRequest,
    RunResult,
    RunStatus,
    TaskStatus,
    WorkerRunSummary,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.worker import FactoryWorker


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


def _init_git_repo(repo_path: Path, *, marker_name: str, db_path: Path, wt_dir: Path) -> None:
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
    (repo_path / marker_name).write_text("repo marker\n", encoding="utf-8")
    test_cmd_json = json.dumps(
        f'"{sys.executable}" -c "from pathlib import Path; assert Path({marker_name!r}).exists()"'
    )
    (repo_path / "factory.yaml").write_text(
        f"""
db_path: {str(db_path)!r}
worktree_base_dir: {str(wt_dir)!r}
commands:
  test_cmd: {test_cmd_json}
  lint_cmd: "N/A"
  e2e_cmd: "N/A"
roles:
  spec_writer:
    runner: fake-writer
    model: m1
  builder:
    runner: fake-builder
    model: m1
  auditor:
    runner: fake-auditor
    model: m2
stage_overrides:
  check:
    commands: ["test_cmd"]
""",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _build_worker_stack(
    db_path: Path,
    wt_dir: Path,
    writer: FakeAgentRunner,
    builder: FakeAgentRunner,
    auditor: FakeAgentRunner,
) -> tuple[FactoryWorker, SqliteTaskStore, SddPipelineOrchestrator]:
    store = SqliteTaskStore(db_path)
    store.initialize()
    worktrees = GitWorktreeManager(wt_dir)
    registry = RunnerRegistry()
    registry.register("fake-writer", writer)
    registry.register("fake-builder", builder)
    registry.register("fake-auditor", auditor)
    checker = SubprocessChecker()
    orch = SddPipelineOrchestrator(store, worktrees, registry, checker)
    worker = FactoryWorker(
        store=store,
        orchestrator=orch,
        config_resolver=lambda repo: replace(
            load_factory_config(repo), budget=BudgetConfig(max_order_calls=20, max_month_calls=100)
        ),
    )
    return worker, store, orch


def test_worker_processes_multi_repo_queue_with_dynamic_config(tmp_path: Path) -> None:
    db_path = tmp_path / "shared_factory.db"
    wt_dir = tmp_path / "worktrees"
    repo_a = tmp_path / "repo_a"
    repo_b = tmp_path / "repo_b"
    _init_git_repo(repo_a, marker_name="MARKER_A.txt", db_path=db_path, wt_dir=wt_dir)
    _init_git_repo(repo_b, marker_name="MARKER_B.txt", db_path=db_path, wt_dir=wt_dir)

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Spec ok"),
    )

    def build_handler(req: RunRequest, n: int) -> RunResult:
        (req.workspace_dir / "impl.py").write_text(f"STEP = {n}\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built")

    builder = FakeAgentRunner("fake-builder", build_handler)
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"),
    )

    worker, store, orch = _build_worker_stack(db_path, wt_dir, writer, builder, auditor)
    cfg_a = load_factory_config(repo_a)
    cfg_b = load_factory_config(repo_b)

    orch.enqueue_task(repo_a, "Task for repo A", cfg_a, task_id="task-a")
    orch.enqueue_task(repo_b, "Task for repo B", cfg_b, task_id="task-b")

    summary: WorkerRunSummary = worker.run_loop(
        poll_interval_sec=0.0,
        max_tasks=2,
        sleep_fn=lambda _: None,
    )

    assert summary.recovered_tasks == 0
    assert summary.processed_tasks == 2
    assert summary.completed_tasks == 2
    assert summary.failed_tasks == 0
    assert summary.stopped_by_signal is False
    assert summary.last_task_id == "task-b"

    task_a = store.get_task("task-a")
    task_b = store.get_task("task-b")
    assert task_a is not None and task_a.status == TaskStatus.COMPLETED
    assert task_b is not None and task_b.status == TaskStatus.COMPLETED
    assert (Path(task_a.worktree_path) / "MARKER_A.txt").is_file()
    assert not (Path(task_a.worktree_path) / "MARKER_B.txt").exists()
    assert (Path(task_b.worktree_path) / "MARKER_B.txt").is_file()
    assert not (Path(task_b.worktree_path) / "MARKER_A.txt").exists()


def test_worker_recovers_stale_running_task_on_start_and_resumes_stage(tmp_path: Path) -> None:
    db_path = tmp_path / "factory.db"
    wt_dir = tmp_path / "worktrees"
    repo = tmp_path / "repo"
    _init_git_repo(repo, marker_name="MARKER.txt", db_path=db_path, wt_dir=wt_dir)

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Consolidate"),
    )
    builder = FakeAgentRunner(
        "fake-builder",
        lambda req, n: (
            (req.workspace_dir / "resumed.py").write_text("OK = True\n", encoding="utf-8"),
            RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built after crash"),
        )[1],
    )
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"),
    )

    worker, store, orch = _build_worker_stack(db_path, wt_dir, writer, builder, auditor)
    cfg = load_factory_config(repo)
    orch.enqueue_task(repo, "Crashed build task", cfg, task_id="task-crash")
    # Simulate crash while RUNNING in build stage
    store.transition_task("task-crash", TaskStatus.RUNNING, current_stage="build")

    summary = worker.run_loop(
        poll_interval_sec=0.0,
        max_tasks=1,
        recover_on_start=True,
        sleep_fn=lambda _: None,
    )

    assert summary.recovered_tasks == 1
    assert summary.processed_tasks == 1
    assert summary.completed_tasks == 1
    assert summary.last_task_id == "task-crash"

    finished = store.get_task("task-crash")
    assert finished is not None
    assert finished.status == TaskStatus.COMPLETED

    # writer should only have been called once (for consolidate), NOT for spec!
    assert len(writer.calls) == 1
    assert "Stage: consolidate" in writer.calls[0].prompt
    assert len(builder.calls) == 1
    assert "Stage: build" in builder.calls[0].prompt


def test_worker_stops_gracefully_after_current_task_and_counts_idle_cycles(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "factory.db"
    wt_dir = tmp_path / "worktrees"
    repo = tmp_path / "repo"
    _init_git_repo(repo, marker_name="MARKER.txt", db_path=db_path, wt_dir=wt_dir)

    stop_flag = {"requested": False}

    writer = FakeAgentRunner(
        "fake-writer",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Spec/Consolidate"),
    )

    def build_handler(req: RunRequest, n: int) -> RunResult:
        # Simulate SIGTERM arriving while task 1 is in progress
        stop_flag["requested"] = True
        (req.workspace_dir / "one.py").write_text("ONE = 1\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built 1")

    builder = FakeAgentRunner("fake-builder", build_handler)
    auditor = FakeAgentRunner(
        "fake-auditor",
        lambda req, n: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"),
    )

    worker, store, orch = _build_worker_stack(db_path, wt_dir, writer, builder, auditor)
    cfg = load_factory_config(repo)
    orch.enqueue_task(repo, "First task", cfg, task_id="t1")
    orch.enqueue_task(repo, "Second task", cfg, task_id="t2")

    summary = worker.run_loop(
        poll_interval_sec=0.0,
        stop_requested=lambda: stop_flag["requested"],
        sleep_fn=lambda _: None,
    )

    assert summary.processed_tasks == 1
    assert summary.completed_tasks == 1
    assert summary.stopped_by_signal is True
    assert summary.last_task_id == "t1"
    assert store.get_task("t1").status == TaskStatus.COMPLETED
    assert store.get_task("t2").status == TaskStatus.QUEUED

    # Empty queue with max_cycles=2 counts idle_cycles and sleeps
    sleeps: list[float] = []
    store.transition_task("t2", TaskStatus.CANCELLED)
    idle_summary = worker.run_loop(
        poll_interval_sec=2.5,
        max_cycles=2,
        sleep_fn=sleeps.append,
    )
    assert idle_summary.processed_tasks == 0
    assert idle_summary.idle_cycles == 2
    assert sleeps == [2.5]


def test_unconfigured_worker_stops_before_first_agent_and_can_retry(tmp_path: Path) -> None:
    db = tmp_path / "factory.db"
    trees, repo = tmp_path / "worktrees", tmp_path / "repo"
    _init_git_repo(repo, marker_name="MARKER.txt", db_path=db, wt_dir=trees)

    def unexpected(request, attempt):
        raise AssertionError("No call is authorized")

    agents = [FakeAgentRunner("fake-" + role, unexpected)
              for role in ("writer", "builder", "auditor")]
    _, store, orch = _build_worker_stack(db, trees, *agents)
    cfg = replace(load_factory_config(repo), budget=BudgetConfig(max_order_calls=0))
    task = orch.enqueue_task(repo, "demo", cfg)
    worker = FactoryWorker(store, orch, lambda path: cfg)
    stopped = worker.run_once()
    assert stopped.status == TaskStatus.FAILED
    assert "límite de llamadas por tarea" in stopped.error
    assert not any(agent.calls for agent in agents)
    assert worker.run_once() is None
    assert orch.retry_task(task.task_id, config=cfg).status == TaskStatus.QUEUED
