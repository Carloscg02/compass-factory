"""TDD tests for task dependencies (depends_on_task_id) end-to-end."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore, TaskNotFoundError
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.cli import app
from compass_factory.core.fsm import DependencyNotMetError, InvalidDependencyError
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
    TelegramInlineButton,
    TelegramUpdate,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.telegram_bot import TelegramBotService

cli_runner = CliRunner()


class FakeAgentRunner:
    def __init__(self, fail_for_title: str | None = None) -> None:
        self.name = "agy"
        self.fail_for_title = fail_for_title
        self.calls: list[str] = []

    def run(self, request: RunRequest) -> RunResult:
        self.calls.append(request.prompt)
        if self.fail_for_title and self.fail_for_title in request.prompt:
            return RunResult(
                status=RunStatus.ERROR,
                exit_code=1,
                output="",
                error="Forced build failure",
                runner="agy",
            )
        (request.workspace_dir / "work.txt").write_text("done\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok", runner="agy")


class FakeNotifier:
    def __init__(self) -> None:
        self.events: list[NotificationEvent] = []

    def notify(self, event: NotificationEvent) -> None:
        self.events.append(event)


class FakeTelegramClient:
    def __init__(self, updates: list[TelegramUpdate]) -> None:
        self.updates = list(updates)
        self.sent: list[str] = []

    def get_updates(
        self, *, offset: int | None = None, timeout_sec: int = 20
    ) -> list[TelegramUpdate]:
        batch = list(self.updates)
        self.updates.clear()
        return batch

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        inline_keyboard: tuple[tuple[TelegramInlineButton, ...], ...] = (),
    ) -> int:
        self.sent.append(text)
        return len(self.sent)

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        pass


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Init"], cwd=repo, check=True, capture_output=True)


def _make_config(tmp_path: Path, db_path: Path) -> FactoryConfig:
    return FactoryConfig(
        db_path=db_path,
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(worktree_setup_cmd="N/A", test_cmd="true", lint_cmd="true"),
        roles={"builder": RoleRoutingConfig(runner="agy", model="fast")},
        stages=(
            PipelineStageConfig(
                id="build",
                kind=StageKind.AGENT,
                role="builder",
                max_retries=0,
            ),
        ),
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(),
    )


def test_sqlite_migration_adds_depends_on_task_id_and_index_idempotently(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE tasks (
            task_id TEXT PRIMARY KEY,
            repo_path TEXT NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL,
            current_stage TEXT NOT NULL,
            paused_from_stage TEXT,
            retry_after TEXT,
            worktree_path TEXT,
            branch_name TEXT,
            error TEXT,
            total_input_tokens INTEGER NOT NULL DEFAULT 0,
            total_output_tokens INTEGER NOT NULL DEFAULT 0,
            total_cached_tokens INTEGER NOT NULL DEFAULT 0,
            total_cost_usd REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO tasks (task_id, repo_path, title, status, current_stage, created_at, updated_at)
        VALUES (
            'legacy-1', '/repo', 'Legacy task', 'QUEUED', 'spec',
            '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
        );
        """
    )
    conn.close()

    store = SqliteTaskStore(db_path)
    store.initialize()
    store.initialize()  # Idempotent second call

    legacy = store.get_task("legacy-1")
    assert legacy is not None
    assert legacy.depends_on_task_id is None

    conn = sqlite3.connect(db_path)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(tasks);").fetchall()}
    indexes = {row[1] for row in conn.execute("PRAGMA index_list(tasks);").fetchall()}
    conn.close()
    assert "depends_on_task_id" in cols
    assert "idx_tasks_depends_on" in indexes


def test_create_task_validates_dependency_integrity_and_cycles(tmp_path: Path) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    with pytest.raises(InvalidDependencyError):
        store.create_task("task-self", "/repo", "Self", depends_on_task_id="task-self")

    with pytest.raises(InvalidDependencyError):
        store.create_task("task-empty", "/repo", "Empty", depends_on_task_id="   ")

    with pytest.raises(TaskNotFoundError):
        store.create_task("task-missing-parent", "/repo", "Missing", depends_on_task_id="nope")

    store.create_task("task-failed", "/repo", "Failed parent")
    store.transition_task("task-failed", TaskStatus.FAILED, error="boom")
    with pytest.raises(InvalidDependencyError):
        store.create_task("task-child-failed", "/repo", "Child", depends_on_task_id="task-failed")

    store.create_task("task-cancelled", "/repo", "Cancelled parent")
    store.transition_task("task-cancelled", TaskStatus.CANCELLED, error="stop")
    with pytest.raises(InvalidDependencyError):
        store.create_task(
            "task-child-cancelled", "/repo", "Child", depends_on_task_id="task-cancelled"
        )

    # Cycle detection if a DB row already forms a cycle or self-ref
    store.create_task("task-a", "/repo", "A")
    store.create_task("task-b", "/repo", "B", depends_on_task_id="task-a")
    conn = sqlite3.connect(tmp_path / "factory.db")
    conn.execute("UPDATE tasks SET depends_on_task_id = 'task-b' WHERE task_id = 'task-a';")
    conn.commit()
    conn.close()
    with pytest.raises(InvalidDependencyError):
        store.create_task("task-c", "/repo", "C", depends_on_task_id="task-b")


def test_claim_next_runnable_task_avoids_head_of_line_blocking_and_unblocks_on_complete(
    tmp_path: Path,
) -> None:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    store.create_task("task-a", "/repo", "Parent A")
    store.create_task("task-b", "/repo", "Dependent B", depends_on_task_id="task-a")
    store.create_task("task-c", "/repo", "Independent C")

    # Claim 1 -> task-a
    c1 = store.claim_next_runnable_task()
    assert c1 is not None and c1.task_id == "task-a"

    # task-b is blocked by task-a (RUNNING); claim must skip task-b and return task-c!
    c2 = store.claim_next_runnable_task()
    assert c2 is not None and c2.task_id == "task-c"

    # No runnable tasks left while task-a is still RUNNING
    assert store.claim_next_runnable_task() is None

    # Complete task-a -> task-b becomes claimable!
    store.transition_task("task-a", TaskStatus.COMPLETED)
    c3 = store.claim_next_runnable_task()
    assert c3 is not None and c3.task_id == "task-b"


def test_direct_run_task_raises_dependency_not_met_and_failure_cascades_transitively(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    db_path = tmp_path / "factory.db"
    cfg = _make_config(tmp_path, db_path)
    store = SqliteTaskStore(db_path)
    store.initialize()
    notifier = FakeNotifier()
    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner(fail_for_title="Parent A"))
    orch = SddPipelineOrchestrator(
        store,
        GitWorktreeManager(cfg.worktree_base_dir),
        registry,
        SubprocessChecker(),
        notifier=notifier,
    )

    a = orch.enqueue_task(repo, "Parent A", cfg, task_id="task-a")
    b = orch.enqueue_task(repo, "Child B", cfg, task_id="task-b", depends_on_task_id=a.task_id)
    d = orch.enqueue_task(
        repo, "Grandchild D", cfg, task_id="task-d", depends_on_task_id=b.task_id
    )

    # Direct execution of B while A is QUEUED must raise DependencyNotMetError & leave B QUEUED
    with pytest.raises(DependencyNotMetError):
        orch.run_task(b.task_id, repo, cfg)
    b_after = store.get_task(b.task_id)
    assert b_after is not None and b_after.status == TaskStatus.QUEUED

    # Running A fails -> B and D must transitively transition to FAILED with dependency_gate step
    a_failed = orch.run_task(a.task_id, repo, cfg)
    assert a_failed.status == TaskStatus.FAILED

    for dep_id in (b.task_id, d.task_id):
        dep_task = store.get_task(dep_id)
        assert dep_task is not None and dep_task.status == TaskStatus.FAILED
        steps = store.list_step_runs(dep_id)
        assert any(
            s.stage_id == "dependency_gate"
            and s.runner == "dependency_gate"
            and s.status == "failure"
            for s in steps
        )
        assert any(
            ev.event_type == "task_failed" and ev.task_id == dep_id for ev in notifier.events
        )

    # Also verify cancel_task cascades to dependents
    p = orch.enqueue_task(repo, "Parent P", cfg, task_id="task-p")
    q = orch.enqueue_task(repo, "Child Q", cfg, task_id="task-q", depends_on_task_id=p.task_id)
    orch.cancel_task(p.task_id, reason="No longer needed")
    q_after = store.get_task(q.task_id)
    assert q_after is not None and q_after.status == TaskStatus.FAILED


def test_cli_and_telegram_support_depends_on_flag_and_display(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    db_path = tmp_path / "factory.db"
    (repo / "factory.yaml").write_text(f"db_path: {db_path}\n", encoding="utf-8")

    # Enqueue parent task via CLI
    res1 = cli_runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--task",
            "Parent task",
            "--task-id",
            "parent-1",
            "--enqueue-only",
            "--json",
        ],
    )
    assert res1.exit_code == 0, res1.output

    # Enqueue child task with --depends-on via CLI
    res2 = cli_runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--task",
            "Child task",
            "--task-id",
            "child-1",
            "--depends-on",
            "parent-1",
            "--enqueue-only",
            "--json",
        ],
    )
    assert res2.exit_code == 0, res2.output
    payload = json.loads(res2.stdout)
    assert payload["depends_on_task_id"] == "parent-1"

    # CLI status & logs show depends_on_task_id
    status_res = cli_runner.invoke(app, ["status", "child-1", "--db", str(db_path)])
    assert status_res.exit_code == 0
    assert "parent-1" in status_res.stdout

    logs_res = cli_runner.invoke(app, ["logs", "child-1", "--db", str(db_path)])
    assert logs_res.exit_code == 0
    assert "parent-1" in logs_res.stdout

    # CLI run with invalid --depends-on exits cleanly with code 1
    bad_res = cli_runner.invoke(
        app,
        [
            "run",
            "--repo",
            str(repo),
            "--task",
            "Bad child",
            "--depends-on",
            "missing-parent",
            "--enqueue-only",
        ],
    )
    assert bad_res.exit_code == 1

    # Telegram /run <alias> --depends-on <id> <title>, /status, /logs, /help
    store = SqliteTaskStore(db_path)
    store.initialize()
    cfg = _make_config(tmp_path, db_path)
    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner())
    orch = SddPipelineOrchestrator(
        store,
        GitWorktreeManager(cfg.worktree_base_dir),
        registry,
        SubprocessChecker(),
    )
    tg_client = FakeTelegramClient(
        [
            TelegramUpdate(update_id=1, chat_id=100, text="/help"),
            TelegramUpdate(
                update_id=2,
                chat_id=100,
                text="/run demo --depends-on parent-1 Telegram dependent task",
            ),
            TelegramUpdate(update_id=3, chat_id=100, text="/status"),
            TelegramUpdate(update_id=4, chat_id=100, text="/logs child-1"),
            TelegramUpdate(
                update_id=5,
                chat_id=100,
                text="/run --depends-on parent-1 demo Flag before alias",
            ),
        ]
    )
    bot = TelegramBotService(
        client=tg_client,
        store=store,
        orchestrator=orch,
        config_resolver=lambda _p: cfg,
        allowed_chat_ids=(100,),
        repo_aliases={"demo": repo},
    )
    summary = bot.poll_once()
    assert summary.commands_executed == 5
    assert "--depends-on" in tg_client.sent[0]
    assert "depends_on=parent-1" in tg_client.sent[1]
    assert "depends_on=parent-1" in tg_client.sent[2]
    assert "parent-1" in tg_client.sent[3]
    assert "depends_on=parent-1" in tg_client.sent[4]
