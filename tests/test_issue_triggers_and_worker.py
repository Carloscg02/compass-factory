"""TDD tests for SQLite issue dedup, IssueTriggerService, worker polling, and CLI issues sync."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.cli import app
from compass_factory.core.fsm import DuplicateIssueTaskError
from compass_factory.core.issue_triggers import (
    IssueTriggerService,
    build_issue_context_brief,
    build_issue_task_id,
    build_issue_task_title,
)
from compass_factory.core.models import (
    BudgetConfig,
    FactoryConfig,
    GitHubIssue,
    IssueTriggerConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    TaskStatus,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.worker import FactoryWorker
from compass_factory.ports.issue_tracker import IssueTrackerError

cli_runner = CliRunner()


class _FakeIssueTracker:
    def __init__(
        self,
        issues: list[GitHubIssue] | None = None,
        *,
        fail_on_list: bool = False,
        fail_on_edit: set[int] | None = None,
    ) -> None:
        self.issues = list(issues or [])
        self.fail_on_list = fail_on_list
        self.fail_on_edit = set(fail_on_edit or set())
        self.list_calls: list[tuple[Path, str, int]] = []
        self.label_updates: list[tuple[Path, int, tuple[str, ...], tuple[str, ...]]] = []
        self.comments: list[tuple[Path, int, str]] = []

    def list_open_issues(
        self,
        repo_path: Path,
        *,
        label: str,
        limit: int = 50,
    ) -> list[GitHubIssue]:
        self.list_calls.append((repo_path, label, limit))
        if self.fail_on_list:
            raise IssueTrackerError("Simulated gh API outage")
        return [issue for issue in self.issues if label in issue.labels][:limit]

    def update_labels(
        self,
        repo_path: Path,
        issue_number: int,
        *,
        add_labels: tuple[str, ...] | list[str] = (),
        remove_labels: tuple[str, ...] | list[str] = (),
    ) -> None:
        if issue_number in self.fail_on_edit:
            raise IssueTrackerError(f"Simulated edit failure on #{issue_number}")
        self.label_updates.append(
            (repo_path, issue_number, tuple(add_labels), tuple(remove_labels))
        )
        for idx, issue in enumerate(self.issues):
            if issue.number == issue_number:
                labels = [lbl for lbl in issue.labels if lbl not in remove_labels]
                for lbl in add_labels:
                    if lbl not in labels:
                        labels.append(lbl)
                self.issues[idx] = GitHubIssue(
                    number=issue.number,
                    title=issue.title,
                    body=issue.body,
                    url=issue.url,
                    labels=tuple(labels),
                    state=issue.state,
                    author=issue.author,
                )

    def add_comment(self, repo_path: Path, issue_number: int, body: str) -> None:
        self.comments.append((repo_path, issue_number, body))


class _DummyRunner:
    def __init__(self, name: str = "agy") -> None:
        self.name = name

    def run(self, request: RunRequest) -> RunResult:
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")


def _make_config(
    tmp_path: Path,
    db_path: Path,
    *,
    issues: IssueTriggerConfig | None = None,
) -> FactoryConfig:
    wf_loader = FileWorkflowLoader()
    return FactoryConfig(
        db_path=db_path,
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=None,
        commands=VerificationCommands(),
        roles={
            "spec_writer": RoleRoutingConfig("agy", "default"),
            "builder": RoleRoutingConfig("agy", "default"),
            "auditor": RoleRoutingConfig("agy", "default"),
        },
        stages=wf_loader.load("sdd").stages,
        issues=issues or IssueTriggerConfig(),
    )


def test_sqlite_migration_and_issue_deduplication_across_repos(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    # Create a pre-Spec-12 tasks table without source_issue_number / source_issue_url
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
        """
    )
    conn.commit()
    conn.close()

    store = SqliteTaskStore(db_path)
    store.initialize()
    # Second initialize call must be idempotent
    store.initialize()

    repo_a = str((tmp_path / "repo_a").resolve())
    repo_b = str((tmp_path / "repo_b").resolve())

    t1 = store.create_task(
        "issue-15-a",
        repo_a,
        "Issue #15: Fix bug",
        source_issue_number=15,
        source_issue_url="https://example.invalid/org/a/issues/15",
    )
    assert t1.source_issue_number == 15
    assert t1.source_issue_url == "https://example.invalid/org/a/issues/15"

    found = store.get_task_by_source_issue(repo_a, 15)
    assert found is not None
    assert found.task_id == "issue-15-a"
    assert store.get_task_by_source_issue(repo_b, 15) is None

    # Duplicate (repo_path, source_issue_number) must fail with DuplicateIssueTaskError
    with pytest.raises(DuplicateIssueTaskError):
        store.create_task(
            "issue-15-a-dup",
            repo_a,
            "Duplicate attempt",
            source_issue_number=15,
            source_issue_url="https://example.invalid/org/a/issues/15",
        )

    # Concurrent deterministic task_id collision for the SAME (repo_path, source_issue_number)
    # must still raise DuplicateIssueTaskError instead of raw sqlite3.IntegrityError
    with pytest.raises(DuplicateIssueTaskError):
        store.create_task(
            "issue-15-a",
            repo_a,
            "Concurrent duplicate attempt with identical task_id",
            source_issue_number=15,
            source_issue_url="https://example.invalid/org/a/issues/15",
        )

    # Same issue number in a DIFFERENT repo is allowed
    t2 = store.create_task(
        "issue-15-b",
        repo_b,
        "Issue #15: Other repo",
        source_issue_number=15,
    )
    assert t2.source_issue_number == 15

    # Unrelated task_id collision (different repo/issue) must still raise IntegrityError
    with pytest.raises(sqlite3.IntegrityError):
        store.create_task(
            "issue-15-a",
            repo_b,
            "Unrelated task_id collision",
            source_issue_number=99,
        )

    # Tasks without source_issue_number (NULL) can coexist in the same repo
    t3 = store.create_task("manual-1", repo_a, "Manual 1")
    t4 = store.create_task("manual-2", repo_a, "Manual 2")
    assert t3.source_issue_number is None
    assert t4.source_issue_number is None


def test_issue_trigger_service_sync_idempotency_dry_run_and_partial_errors(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "demo-repo"
    repo.mkdir()
    db_path = tmp_path / "factory.db"
    store = SqliteTaskStore(db_path)
    store.initialize()

    registry = RunnerRegistry()
    registry.register("agy", _DummyRunner("agy"))
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )

    issue_10 = GitHubIssue(
        number=10,
        title="Add health endpoint",
        body="Expose /healthz returning 200 OK.",
        url="https://example.invalid/org/demo/issues/10",
        labels=("send-to-factory", "enhancement"),
        author="alice",
    )
    issue_11 = GitHubIssue(
        number=11,
        title="Already queued on GitHub",
        body="Should be skipped via label.",
        url="https://example.invalid/org/demo/issues/11",
        labels=("send-to-factory", "factory-queued"),
        author="bob",
    )
    tracker = _FakeIssueTracker([issue_10, issue_11])
    service = IssueTriggerService(tracker=tracker, store=store, orchestrator=orchestrator)

    cfg = _make_config(
        tmp_path,
        db_path,
        issues=IssueTriggerConfig(
            enabled=True,
            trigger_label="send-to-factory",
            queued_label="factory-queued",
            remove_trigger_label=True,
            comment_on_enqueue=True,
            pause_after_spec=True,
            workflow="odd",
        ),
    )

    # Dry-run makes zero DB writes and zero GitHub mutations
    dry_report = service.sync_repo(repo, cfg, dry_run=True)
    assert dry_report.dry_run is True
    assert dry_report.scanned == 2
    assert dry_report.would_enqueue == 1
    assert dry_report.skipped_already_queued == 1
    assert dry_report.enqueued == 0
    assert store.list_tasks() == []
    assert tracker.label_updates == []
    assert tracker.comments == []

    # Real sync enqueues issue #10 once, transitions labels, and comments task_id
    report1 = service.sync_repo(repo, cfg, dry_run=False)
    assert report1.enqueued == 1
    assert report1.skipped_already_queued == 1
    assert report1.skipped_duplicate == 0
    assert report1.errors == 0

    expected_task_id = build_issue_task_id(repo, 10)
    task = store.get_task(expected_task_id)
    assert task is not None
    assert task.title == build_issue_task_title(issue_10)
    assert task.source_issue_number == 10
    assert task.source_issue_url == issue_10.url
    assert task.pause_after_spec is True
    assert task.workflow_name == "odd"
    assert task.context_brief == build_issue_context_brief(issue_10)
    assert "Expose /healthz returning 200 OK." in (task.context_brief or "")

    assert len(tracker.label_updates) == 1
    assert tracker.label_updates[0][1] == 10
    assert tracker.label_updates[0][2] == ("factory-queued",)
    assert tracker.label_updates[0][3] == ("send-to-factory",)
    assert len(tracker.comments) == 1
    assert expected_task_id in tracker.comments[0][2]

    # Even if someone re-adds send-to-factory and removes factory-queued, SQLite dedup stops it
    tracker.issues[0] = GitHubIssue(
        number=10,
        title="Add health endpoint",
        body="Expose /healthz returning 200 OK.",
        url=issue_10.url,
        labels=("send-to-factory",),
        author="alice",
    )
    report2 = service.sync_repo(repo, cfg, dry_run=False)
    assert report2.enqueued == 0
    assert report2.skipped_duplicate == 1
    assert len(store.list_tasks()) == 1
    assert len(tracker.comments) == 1

    # Partial tracker mutation error on issue #12 does not abort issue #13
    tracker.issues.extend(
        [
            GitHubIssue(
                number=12,
                title="Edit fails",
                body="Body 12",
                url="https://example.invalid/org/demo/issues/12",
                labels=("send-to-factory",),
            ),
            GitHubIssue(
                number=13,
                title="Edit succeeds",
                body="Body 13",
                url="https://example.invalid/org/demo/issues/13",
                labels=("send-to-factory",),
            ),
        ]
    )
    tracker.fail_on_edit.add(12)
    report3 = service.sync_repo(repo, cfg, dry_run=False)
    assert report3.enqueued == 2
    assert report3.errors == 1
    assert store.get_task_by_source_issue(str(repo.resolve()), 12) is not None
    assert store.get_task_by_source_issue(str(repo.resolve()), 13) is not None


def test_issue_trigger_service_maps_concurrent_enqueue_race_to_skipped_duplicate(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "race-repo"
    repo.mkdir()
    db_path = tmp_path / "race.db"
    real_store = SqliteTaskStore(db_path)
    real_store.initialize()

    winner_task_id = build_issue_task_id(repo, 42)
    resolved_repo_str = str(repo.resolve())

    class _RacingTaskStore:
        def __init__(self) -> None:
            self._injected = False

        def get_task_by_source_issue(self, repo_path: str, issue_number: int) -> object:
            if not self._injected and issue_number == 42:
                self._injected = True
                # Simulate another worker committing the exact deterministic task_id
                # between this worker's pre-check and enqueue_task().
                real_store.create_task(
                    winner_task_id,
                    resolved_repo_str,
                    "Issue #42: Concurrent winner",
                    source_issue_number=42,
                    source_issue_url="https://example.invalid/org/race/issues/42",
                )
                return None
            return real_store.get_task_by_source_issue(repo_path, issue_number)

        def __getattr__(self, name: str) -> object:
            return getattr(real_store, name)

    racing_store = _RacingTaskStore()
    registry = RunnerRegistry()
    registry.register("agy", _DummyRunner("agy"))
    orchestrator = SddPipelineOrchestrator(
        store=racing_store,  # type: ignore[arg-type]
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )

    tracker = _FakeIssueTracker(
        [
            GitHubIssue(
                number=42,
                title="Raced issue",
                body="Concurrent sync race",
                url="https://example.invalid/org/race/issues/42",
                labels=("send-to-factory",),
            )
        ]
    )
    service = IssueTriggerService(
        tracker=tracker,
        store=racing_store,  # type: ignore[arg-type]
        orchestrator=orchestrator,
    )
    cfg = _make_config(tmp_path, db_path, issues=IssueTriggerConfig(enabled=True))

    report = service.sync_repo(repo, cfg, dry_run=False)
    assert report.scanned == 1
    assert report.enqueued == 0
    assert report.skipped_duplicate == 1
    assert report.errors == 0
    assert len(report.items) == 1
    assert report.items[0].action == "skipped_duplicate"
    assert report.items[0].task_id == winner_task_id
    assert len(real_store.list_tasks()) == 1
    assert tracker.label_updates == []
    assert tracker.comments == []


def _init_real_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "ci@example.invalid"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "CI"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    worktrees_dir = str((repo_path.parent / ".worktrees").resolve())
    (repo_path / "factory.yaml").write_text(
        f"""
workflow: odd
worktree_base_dir: {worktrees_dir!r}
commands:
  test_cmd: "N/A"
  lint_cmd: "N/A"
  e2e_cmd: "N/A"
git_sync:
  fetch_before_worktree: false
  merge_before_push: false
issues:
  enabled: true
  trigger_label: "send-to-factory"
  queued_label: "factory-queued"
  comment_on_enqueue: true
""",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def test_worker_poll_issues_executes_enqueued_task_and_tolerates_tracker_errors(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "git-repo"
    _init_real_git_repo(repo)
    db_path = tmp_path / "factory.db"
    store = SqliteTaskStore(db_path)
    store.initialize()

    class _ApprovingRunner:
        def __init__(self, name: str) -> None:
            self.name = name

        def run(self, request: RunRequest) -> RunResult:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="SPEC_DECISION: PROCEED\nVERDICT: APPROVED",
            )

    registry = RunnerRegistry()
    for runner_name in ("agy", "claude", "codex", "opencode"):
        registry.register(runner_name, _ApprovingRunner(runner_name))

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )

    from compass_factory.adapters.config_loader import CascadeConfigLoader

    loader = CascadeConfigLoader()
    cfg = loader.load(repo_path=repo)
    cfg = FactoryConfig(
        budget=BudgetConfig(max_order_calls=20, max_month_calls=100),
        db_path=db_path,
        worktree_base_dir=tmp_path / ".worktrees",
        brain_path=cfg.brain_path,
        commands=cfg.commands,
        roles=cfg.roles,
        stages=cfg.stages,
        git_sync=cfg.git_sync,
        workflow=cfg.workflow,
        issues=cfg.issues,
    )

    tracker = _FakeIssueTracker(
        [
            GitHubIssue(
                number=21,
                title="Poll issue from worker",
                body="Implement feature 21",
                url="https://example.invalid/org/repo/issues/21",
                labels=("send-to-factory",),
            )
        ],
        fail_on_list=True,
    )
    trigger_service = IssueTriggerService(
        tracker=tracker, store=store, orchestrator=orchestrator
    )

    # First run with poll_issues=False does NOT call tracker
    worker_no_poll = FactoryWorker(
        store=store,
        orchestrator=orchestrator,
        config_resolver=lambda _p: cfg,
        issue_trigger_service=trigger_service,
        issue_poll_repos=[repo],
    )
    no_poll_summary = worker_no_poll.run_loop(
        max_cycles=1, poll_issues=False, sleep_fn=lambda _s: None
    )
    assert no_poll_summary.issues_enqueued == 0
    assert tracker.list_calls == []

    # Second run with poll_issues=True survives IssueTrackerError in cycle 1,
    # then succeeds in cycle 2 and executes the enqueued task immediately.
    def _unblock_after_one_error() -> None:
        tracker.fail_on_list = False

    def _sleep_and_recover(_sec: float) -> None:
        _unblock_after_one_error()

    worker = FactoryWorker(
        store=store,
        orchestrator=orchestrator,
        config_resolver=lambda _p: cfg,
        issue_trigger_service=trigger_service,
        issue_poll_repos=[repo, repo],  # duplicate repo path should be deduplicated
    )
    summary = worker.run_loop(
        max_cycles=2,
        poll_issues=True,
        sleep_fn=_sleep_and_recover,
    )
    assert summary.issues_enqueued == 1
    assert summary.processed_tasks == 1
    assert summary.completed_tasks == 1
    task = store.get_task_by_source_issue(str(repo.resolve()), 21)
    assert task is not None
    assert task.status == TaskStatus.COMPLETED


def test_cli_issues_sync_and_worker_poll_issues_with_gh_stub(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "cli-repo"
    _init_real_git_repo(repo)
    db_path = tmp_path / "cli-factory.db"
    capture_file = tmp_path / "cli_gh_calls.jsonl"

    issues_json_file = tmp_path / "stub_issues.json"
    issues_json_file.write_text(
        json.dumps(
            [
                {
                    "number": 33,
                    "title": "CLI Sync Issue",
                    "body": "Implement CLI issue sync test",
                    "url": "https://example.invalid/org/cli-repo/issues/33",
                    "labels": [{"name": "send-to-factory"}],
                    "state": "OPEN",
                    "author": {"login": "carol"},
                }
            ]
        ),
        encoding="utf-8",
    )

    gh_stub = tmp_path / "gh_cli_stub.py"
    gh_stub.write_text(
        f"#!{sys.executable}\n"
        f"""
import json, sys
from pathlib import Path

argv = sys.argv[1:]
with Path({str(capture_file)!r}).open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\\n")

if argv[:2] == ["issue", "list"]:
    print(Path({str(issues_json_file)!r}).read_text(encoding="utf-8"))
elif argv[:2] in (["issue", "edit"], ["issue", "comment"]):
    print("ok")
""",
        encoding="utf-8",
    )
    gh_stub.chmod(0o755)

    from compass_factory.adapters.gh_issue_tracker import GhIssueTracker

    monkeypatch.setattr(
        "compass_factory.cli.GhIssueTracker",
        lambda: GhIssueTracker(gh_binary=str(gh_stub)),
    )

    class _FastRunner:
        def __init__(self, name: str) -> None:
            self.name = name

        def run(self, request: RunRequest) -> RunResult:
            return RunResult(
                status=RunStatus.SUCCESS,
                exit_code=0,
                output="SPEC_DECISION: PROCEED\nVERDICT: APPROVED",
            )

    fast_registry = RunnerRegistry()
    for runner_name in ("agy", "claude", "codex", "opencode"):
        fast_registry.register(runner_name, _FastRunner(runner_name))
    monkeypatch.setattr(
        "compass_factory.cli.build_default_runner_registry",
        lambda **_kwargs: fast_registry,
    )

    # Dry-run JSON
    dry_res = cli_runner.invoke(
        app,
        ["issues", "sync", "--repo", str(repo), "--db", str(db_path), "--dry-run", "--json"],
    )
    assert dry_res.exit_code == 0, dry_res.output
    dry_payload = json.loads(dry_res.stdout)
    assert dry_payload["dry_run"] is True
    assert dry_payload["would_enqueue"] == 1
    assert dry_payload["enqueued"] == 0

    # Real sync JSON
    sync_res = cli_runner.invoke(
        app,
        ["issues", "sync", "--repo", str(repo), "--db", str(db_path), "--json"],
    )
    assert sync_res.exit_code == 0, sync_res.output
    sync_payload = json.loads(sync_res.stdout)
    assert sync_payload["enqueued"] == 1
    task_id = sync_payload["items"][0]["task_id"]

    # Rich table sync (idempotent duplicate)
    dup_res = cli_runner.invoke(
        app,
        ["issues", "sync", "--repo", str(repo), "--db", str(db_path)],
    )
    assert dup_res.exit_code == 0, dup_res.output
    assert "skipped_duplicate" in dup_res.stdout

    # Status shows source_issue_number and source_issue_url
    status_res = cli_runner.invoke(app, ["status", task_id, "--db", str(db_path)])
    assert status_res.exit_code == 0, status_res.output
    assert "#33" in status_res.stdout
    assert "https://example.invalid/org/cli-repo/issues/33" in status_res.stdout

    # Worker --poll-issues --once --json polls issues and claims the enqueued task
    trusted = tmp_path / "trusted.yaml"
    trusted.write_text("budget: {max_order_calls: 20, max_month_calls: 100}")
    worker_res = cli_runner.invoke(
        app,
        [
            "worker",
            "--global-config",
            str(trusted),
            "--repo",
            str(repo),
            "--db",
            str(db_path),
            "--poll-issues",
            "--once",
            "--json",
        ],
    )
    assert worker_res.exit_code == 0, worker_res.output
    worker_payload = json.loads(worker_res.stdout)
    assert worker_payload["issues_enqueued"] == 0
    assert worker_payload["processed_tasks"] == 1
    assert worker_payload["completed_tasks"] == 1
    assert worker_payload["last_task_id"] == task_id

    # Now add a new issue #34 and confirm `worker --poll-issues --once` enqueues and executes it
    issues_json_file.write_text(
        json.dumps(
            [
                {
                    "number": 34,
                    "title": "Fresh Worker Polled Issue",
                    "body": "Build endpoint 34",
                    "url": "https://example.invalid/org/cli-repo/issues/34",
                    "labels": [{"name": "send-to-factory"}],
                    "state": "OPEN",
                    "author": {"login": "dave"},
                }
            ]
        ),
        encoding="utf-8",
    )
    worker_res_2 = cli_runner.invoke(
        app,
        [
            "worker",
            "--global-config",
            str(trusted),
            "--repo",
            str(repo),
            "--db",
            str(db_path),
            "--poll-issues",
            "--once",
            "--json",
        ],
    )
    assert worker_res_2.exit_code == 0, worker_res_2.output
    worker_payload_2 = json.loads(worker_res_2.stdout)
    assert worker_payload_2["issues_enqueued"] == 1
    assert worker_payload_2["processed_tasks"] == 1
    assert worker_payload_2["completed_tasks"] == 1


def test_cli_issues_sync_formats_workflow_load_error_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "bad-wf-repo"
    repo.mkdir(parents=True)
    (repo / "factory.yaml").write_text(
        """
issues:
  enabled: true
  trigger_label: "send-to-factory"
  workflow: "nonexistent-workflow-profile"
""",
        encoding="utf-8",
    )
    db_path = tmp_path / "bad-wf.db"

    fake_tracker = _FakeIssueTracker(
        [
            GitHubIssue(
                number=77,
                title="Issue with invalid workflow",
                body="Trigger WorkflowLoadError",
                url="https://example.invalid/org/bad-wf/issues/77",
                labels=("send-to-factory",),
            )
        ]
    )
    monkeypatch.setattr("compass_factory.cli.GhIssueTracker", lambda: fake_tracker)

    res = cli_runner.invoke(
        app,
        ["issues", "sync", "--repo", str(repo), "--db", str(db_path)],
    )
    assert res.exit_code == 1
    assert "Error:" in res.output
    assert isinstance(res.exception, SystemExit)


def test_worker_poll_issues_isolates_unexpected_config_error_with_callback(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "bad-cfg-repo"
    repo.mkdir(parents=True)
    db_path = tmp_path / "worker-error-isolation.db"
    store = SqliteTaskStore(db_path)
    store.initialize()

    registry = RunnerRegistry()
    registry.register("agy", _DummyRunner("agy"))
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / ".worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    tracker = _FakeIssueTracker()
    trigger_service = IssueTriggerService(
        tracker=tracker, store=store, orchestrator=orchestrator
    )

    recorded_errors: list[tuple[Path, Exception]] = []

    def _bad_config_resolver(_repo_path: Path) -> FactoryConfig:
        raise RuntimeError("corrupt factory.yaml")

    worker = FactoryWorker(
        store=store,
        orchestrator=orchestrator,
        config_resolver=_bad_config_resolver,
        issue_trigger_service=trigger_service,
        issue_poll_repos=[repo],
        on_issue_sync_error=lambda p, exc: recorded_errors.append((p, exc)),
    )
    summary = worker.run_loop(max_cycles=1, poll_issues=True, sleep_fn=lambda _s: None)
    assert summary.issues_enqueued == 0
    assert summary.processed_tasks == 0
    assert len(recorded_errors) == 1
    assert recorded_errors[0][0] == repo.resolve()
    assert isinstance(recorded_errors[0][1], RuntimeError)
    assert "corrupt factory.yaml" in str(recorded_errors[0][1])

