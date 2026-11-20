"""TDD tests for GitWorktreeManager, WorktreeManagerPort, and WorktreeInfo."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from compass_factory.adapters.git_worktree import (
    GitWorktreeManager,
    WorktreeError,
    WorktreeSetupError,
)
from compass_factory.core.models import WorktreeInfo
from compass_factory.ports.worktree_manager import WorktreeManagerPort


def _init_git_repo(repo_path: Path) -> str:
    """Create a real Git repository with one commit and return its HEAD SHA."""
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
    (repo_path / "README.md").write_text("# Sample Repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    head_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return head_sha


def _branch_exists(repo_path: Path, branch_name: str) -> bool:
    result = subprocess.run(
        ["git", "show-ref", "--verify", f"refs/heads/{branch_name}"],
        cwd=repo_path,
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def test_create_worktree_isolates_changes_without_setup_cmd(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    head_sha = _init_git_repo(repo_path)
    base_dir = tmp_path / "worktrees"

    manager: WorktreeManagerPort = GitWorktreeManager(worktree_base_dir=base_dir)
    info = manager.create_worktree(
        repo_path=repo_path,
        task_id="task-101",
        base_ref="HEAD",
        setup_cmd="N/A",
    )

    assert isinstance(info, WorktreeInfo)
    assert info.task_id == "task-101"
    assert info.repo_path == repo_path.resolve()
    assert info.worktree_path == (base_dir / "task-101").resolve()
    assert info.branch_name == "factory/task-101"
    assert info.base_ref == head_sha
    assert info.setup_executed is False
    assert info.worktree_path.is_dir()

    # Modifying files in the worktree must not alter the main repo or its active branch.
    (info.worktree_path / "README.md").write_text("# Modified in worktree\n", encoding="utf-8")
    assert (repo_path / "README.md").read_text(encoding="utf-8") == "# Sample Repo\n"
    main_branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert main_branch == "main"


def test_create_worktree_rejects_non_git_repo_and_invalid_or_duplicate_task_id(
    tmp_path: Path,
) -> None:
    not_a_repo = tmp_path / "plain-dir"
    not_a_repo.mkdir()
    manager = GitWorktreeManager(worktree_base_dir=tmp_path / "worktrees")

    with pytest.raises(WorktreeError):
        manager.create_worktree(repo_path=not_a_repo, task_id="task-1")

    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)

    for invalid_id in ("", "   ", "..", "../escape", "foo/bar", "bad id"):
        with pytest.raises(WorktreeError):
            manager.create_worktree(repo_path=repo_path, task_id=invalid_id)

    manager.create_worktree(repo_path=repo_path, task_id="task-dup")
    with pytest.raises(WorktreeError):
        manager.create_worktree(repo_path=repo_path, task_id="task-dup")


def test_create_worktree_runs_setup_cmd_inside_worktree(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    base_dir = tmp_path / "worktrees"
    manager = GitWorktreeManager(worktree_base_dir=base_dir)

    info = manager.create_worktree(
        repo_path=repo_path,
        task_id="task-setup-ok",
        setup_cmd="pwd > .setup_cwd && touch .setup_done",
    )

    assert info.setup_executed is True
    assert (info.worktree_path / ".setup_done").is_file()
    recorded_cwd = Path((info.worktree_path / ".setup_cwd").read_text(encoding="utf-8").strip())
    assert recorded_cwd.resolve() == info.worktree_path.resolve()
    assert not (repo_path / ".setup_done").exists()


def test_create_worktree_rolls_back_when_setup_cmd_fails_or_times_out(tmp_path: Path) -> None:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)
    base_dir = tmp_path / "worktrees"
    manager = GitWorktreeManager(worktree_base_dir=base_dir)

    with pytest.raises(WorktreeSetupError):
        manager.create_worktree(
            repo_path=repo_path,
            task_id="task-setup-fail",
            setup_cmd="echo 'boom' >&2 && exit 1",
        )

    assert not (base_dir / "task-setup-fail").exists()
    assert not _branch_exists(repo_path, "factory/task-setup-fail")

    with pytest.raises(WorktreeSetupError):
        manager.create_worktree(
            repo_path=repo_path,
            task_id="task-setup-timeout",
            setup_cmd="sleep 2",
            setup_timeout_sec=1,
        )

    assert not (base_dir / "task-setup-timeout").exists()
    assert not _branch_exists(repo_path, "factory/task-setup-timeout")


def test_list_and_remove_worktrees_filters_factory_branches_and_handles_delete_branch(
    tmp_path: Path,
) -> None:
    repo_path = tmp_path / "repo"
    head_sha = _init_git_repo(repo_path)
    base_dir = tmp_path / "worktrees"
    manager = GitWorktreeManager(worktree_base_dir=base_dir)

    # Create a non-factory worktree manually to confirm list_worktrees ignores it.
    other_wt = tmp_path / "other-wt"
    subprocess.run(
        ["git", "-C", str(repo_path), "worktree", "add", "-b", "feature/other", str(other_wt)],
        check=True,
        capture_output=True,
    )

    wt1 = manager.create_worktree(repo_path=repo_path, task_id="task-a", setup_cmd="echo ok")
    wt2 = manager.create_worktree(repo_path=repo_path, task_id="task-b")

    listed = manager.list_worktrees(repo_path)
    assert [item.task_id for item in listed] == ["task-a", "task-b"]
    for item in listed:
        assert item.base_ref == head_sha
        assert item.setup_executed is False
        assert item.branch_name.startswith("factory/")

    manager.remove_worktree(
        repo_path=repo_path, worktree_path=wt1.worktree_path, delete_branch=False
    )
    assert not wt1.worktree_path.exists()
    assert _branch_exists(repo_path, "factory/task-a")

    manager.remove_worktree(
        repo_path=repo_path, worktree_path=wt2.worktree_path, delete_branch=True
    )
    assert not wt2.worktree_path.exists()
    assert not _branch_exists(repo_path, "factory/task-b")

    remaining = manager.list_worktrees(repo_path)
    assert remaining == []
