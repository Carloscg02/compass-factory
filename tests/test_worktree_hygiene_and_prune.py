"""TDD tests for WorktreeHygieneService and `factory prune` CLI command."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from typer.testing import CliRunner

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.cli import app
from compass_factory.core.hygiene import WorktreeHygieneService
from compass_factory.core.models import TaskStatus

cli_runner = CliRunner()


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("# Hygiene Repo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "Init")


def _branch_exists(repo: Path, branch: str) -> bool:
    proc = subprocess.run(
        ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=repo,
    )
    return proc.returncode == 0


def _set_updated_at(db_path: Path, task_id: str, ts_iso: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE tasks SET updated_at = ? WHERE task_id = ?;", (ts_iso, task_id))
    conn.commit()
    conn.close()


def test_hygiene_protects_active_recent_dirty_and_orphan_worktrees(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    db_path = tmp_path / "factory.db"
    wt_base = tmp_path / "worktrees"
    store = SqliteTaskStore(db_path)
    store.initialize()
    wt_mgr = GitWorktreeManager(wt_base)

    now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    old_ts = (now - timedelta(days=10)).isoformat()
    recent_ts = (now - timedelta(days=2)).isoformat()

    # 1. Active tasks (even if timestamp is old and retention_days=0!)
    active_specs = [
        ("t-queued", TaskStatus.QUEUED),
        ("t-running", TaskStatus.RUNNING),
        ("t-cooldown", TaskStatus.PAUSED_COOLDOWN),
        ("t-awaiting", TaskStatus.AWAITING_APPROVAL),
    ]
    active_wts: dict[str, Path] = {}
    for tid, target_status in active_specs:
        store.create_task(tid, str(repo), f"Active {tid}")
        wt = wt_mgr.create_worktree(repo, tid)
        active_wts[tid] = wt.worktree_path
        if target_status == TaskStatus.RUNNING:
            store.transition_task(tid, TaskStatus.RUNNING)
        elif target_status == TaskStatus.PAUSED_COOLDOWN:
            store.transition_task(tid, TaskStatus.RUNNING)
            store.pause_for_cooldown(tid, retry_after=now.isoformat(), reason="429")
        elif target_status == TaskStatus.AWAITING_APPROVAL:
            store.transition_task(tid, TaskStatus.RUNNING)
            store.transition_task(tid, TaskStatus.AWAITING_APPROVAL)
        _set_updated_at(db_path, tid, old_ts)

    # 2. Recent COMPLETED task (within 7d retention)
    store.create_task("t-recent", str(repo), "Recent completed")
    wt_recent = wt_mgr.create_worktree(repo, "t-recent")
    store.transition_task("t-recent", TaskStatus.RUNNING)
    store.transition_task("t-recent", TaskStatus.COMPLETED)
    _set_updated_at(db_path, "t-recent", recent_ts)

    # 3. Expired COMPLETED dirty worktree
    store.create_task("t-dirty", str(repo), "Old dirty completed")
    wt_dirty = wt_mgr.create_worktree(repo, "t-dirty")
    (wt_dirty.worktree_path / "uncommitted.txt").write_text("unsaved\n", encoding="utf-8")
    store.transition_task("t-dirty", TaskStatus.RUNNING)
    store.transition_task("t-dirty", TaskStatus.COMPLETED)
    _set_updated_at(db_path, "t-dirty", old_ts)

    # 4. Expired COMPLETED clean worktree
    store.create_task("t-clean", str(repo), "Old clean completed")
    wt_clean = wt_mgr.create_worktree(repo, "t-clean")
    store.transition_task("t-clean", TaskStatus.RUNNING)
    store.transition_task("t-clean", TaskStatus.COMPLETED)
    _set_updated_at(db_path, "t-clean", old_ts)

    # 5. Expired CANCELLED dirty worktree (CANCELLED can be pruned even if dirty!)
    store.create_task("t-cancelled", str(repo), "Old cancelled")
    wt_cancelled = wt_mgr.create_worktree(repo, "t-cancelled")
    (wt_cancelled.worktree_path / "wip.txt").write_text("abandoned\n", encoding="utf-8")
    store.transition_task("t-cancelled", TaskStatus.CANCELLED, error="stop")
    _set_updated_at(db_path, "t-cancelled", old_ts)

    # 6. Orphan worktree (not in SQLite)
    wt_orphan = wt_mgr.create_worktree(repo, "t-orphan")

    service = WorktreeHygieneService(store=store, worktree_manager=wt_mgr)

    # Dry-run first: nothing removed on disk
    dry_report = service.prune(
        [repo],
        retention_days=7,
        dry_run=True,
        delete_branches=True,
        include_orphans=False,
        force_dirty=False,
        now=now,
    )
    assert dry_report.dry_run is True
    assert dry_report.scanned == 9
    assert dry_report.pruned == 2  # t-clean and t-cancelled
    assert dry_report.skipped == 7
    assert any(i.task_id == "t-clean" and i.action == "would_prune" for i in dry_report.items)
    assert wt_clean.worktree_path.exists()
    assert wt_cancelled.worktree_path.exists()

    # Real prune with retention_days=7, delete_branches=True
    report = service.prune(
        [repo],
        retention_days=7,
        dry_run=False,
        delete_branches=True,
        include_orphans=False,
        force_dirty=False,
        now=now,
    )
    assert report.pruned == 2
    assert report.errors == 0
    assert not wt_clean.worktree_path.exists()
    assert not wt_cancelled.worktree_path.exists()
    assert not _branch_exists(repo, "factory/t-clean")
    assert not _branch_exists(repo, "factory/t-cancelled")

    # Protected worktrees still exist!
    for wt_path in active_wts.values():
        assert wt_path.exists()
    assert wt_recent.worktree_path.exists()
    assert wt_dirty.worktree_path.exists()
    assert wt_orphan.worktree_path.exists()

    # retention_days=0 still NEVER prunes active tasks, and protects dirty/orphan unless opted in
    report_zero = service.prune(
        [repo],
        retention_days=0,
        dry_run=False,
        include_orphans=False,
        force_dirty=False,
        now=now,
    )
    assert report_zero.pruned == 1  # t-recent
    assert not wt_recent.worktree_path.exists()
    for wt_path in active_wts.values():
        assert wt_path.exists()
    assert wt_dirty.worktree_path.exists()
    assert wt_orphan.worktree_path.exists()

    # Opt-in include_orphans + force_dirty prunes remaining terminal/orphan but NEVER active
    report_force = service.prune(
        [repo],
        retention_days=0,
        dry_run=False,
        include_orphans=True,
        force_dirty=True,
        now=now,
    )
    assert report_force.pruned == 2  # t-dirty and t-orphan
    assert not wt_dirty.worktree_path.exists()
    assert not wt_orphan.worktree_path.exists()
    for wt_path in active_wts.values():
        assert wt_path.exists()


def test_cli_prune_json_and_rich_table_delegates_to_hygiene_service(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    db_path = tmp_path / "factory.db"
    wt_base = tmp_path / "worktrees"
    (repo / "factory.yaml").write_text(
        f"db_path: {db_path}\nworktree_base_dir: {wt_base}\n",
        encoding="utf-8",
    )

    store = SqliteTaskStore(db_path)
    store.initialize()
    wt_mgr = GitWorktreeManager(wt_base)
    store.create_task("t-old", str(repo), "Old done")
    wt_old = wt_mgr.create_worktree(repo, "t-old")
    store.transition_task("t-old", TaskStatus.RUNNING)
    store.transition_task("t-old", TaskStatus.COMPLETED)
    _set_updated_at(db_path, "t-old", (datetime.now(UTC) - timedelta(days=30)).isoformat())

    dry_res = cli_runner.invoke(
        app,
        ["prune", "--repo", str(repo), "--older-than-days", "7", "--dry-run", "--json"],
    )
    assert dry_res.exit_code == 0, dry_res.output
    payload = json.loads(dry_res.stdout)
    assert payload["dry_run"] is True
    assert payload["pruned"] == 1
    assert payload["items"][0]["action"] == "would_prune"
    assert wt_old.worktree_path.exists()

    real_res = cli_runner.invoke(
        app,
        ["prune", "--repo", str(repo), "--older-than-days", "7", "--delete-branches"],
    )
    assert real_res.exit_code == 0, real_res.output
    assert "pruned" in real_res.stdout
    assert not wt_old.worktree_path.exists()
    assert not _branch_exists(repo, "factory/t-old")
