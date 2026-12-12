"""TDD tests for GitWorktreeManager remote sync, safe merge, and hygiene helpers."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from compass_factory.adapters.git_worktree import (
    GitWorktreeManager,
    WorktreeSyncError,
)
from compass_factory.core.models import FastForwardSyncStatus, MergeSyncStatus


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_repo(repo_path: Path, branch: str = "main") -> str:
    repo_path.mkdir(parents=True, exist_ok=True)
    _git(repo_path, "init", "-b", branch)
    _git(repo_path, "config", "user.name", "Test User")
    _git(repo_path, "config", "user.email", "test@example.com")
    (repo_path / "README.md").write_text("# Sample Repo\n", encoding="utf-8")
    _git(repo_path, "add", "README.md")
    _git(repo_path, "commit", "-m", "Initial commit")
    return _git(repo_path, "rev-parse", "HEAD")


def _setup_bare_remote(tmp_path: Path, default_branch: str = "main") -> tuple[Path, Path, Path]:
    """Create a bare remote, local clone, and secondary contributor clone."""
    bare = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", default_branch, str(bare)],
        check=True,
        capture_output=True,
    )

    seed = tmp_path / "seed"
    _init_repo(seed, branch=default_branch)
    _git(seed, "remote", "add", "origin", str(bare))
    _git(seed, "push", "-u", "origin", default_branch)

    local = tmp_path / "local"
    subprocess.run(["git", "clone", str(bare), str(local)], check=True, capture_output=True)
    _git(local, "config", "user.name", "Local User")
    _git(local, "config", "user.email", "local@example.com")

    contrib = tmp_path / "contrib"
    subprocess.run(["git", "clone", str(bare), str(contrib)], check=True, capture_output=True)
    _git(contrib, "config", "user.name", "Contrib User")
    _git(contrib, "config", "user.email", "contrib@example.com")
    return bare, local, contrib


def test_resolve_base_ref_and_merge_without_remote_fallback(tmp_path: Path) -> None:
    repo = tmp_path / "no-remote"
    head_sha = _init_repo(repo)
    (repo / "feature.txt").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", "feature.txt")
    _git(repo, "commit", "-m", "Second commit")
    latest_sha = _git(repo, "rev-parse", "HEAD")

    mgr = GitWorktreeManager(tmp_path / "worktrees")
    sync_auto = mgr.resolve_base_ref(repo, requested_base_ref=None, remote="origin", fetch=True)
    assert sync_auto.fetched is False
    assert sync_auto.target_ref == "HEAD"
    assert sync_auto.resolved_sha == latest_sha

    sync_explicit = mgr.resolve_base_ref(repo, requested_base_ref=head_sha, remote="origin")
    assert sync_explicit.fetched is False
    assert sync_explicit.target_ref == head_sha
    assert sync_explicit.resolved_sha == head_sha

    wt = mgr.create_worktree(repo, "task-no-remote", base_ref=sync_auto.resolved_sha)
    merge_res = mgr.merge_remote_default(wt.worktree_path, remote="origin", fetch=True)
    assert merge_res.status == MergeSyncStatus.SKIPPED_NO_REMOTE


def test_resolve_base_ref_fetches_origin_main_and_master_and_preserves_explicit(
    tmp_path: Path,
) -> None:
    _, local_main, contrib_main = _setup_bare_remote(tmp_path / "case_main", default_branch="main")
    local_initial_sha = _git(local_main, "rev-parse", "HEAD")

    # Advance remote origin/main via contributor
    (contrib_main / "upstream.txt").write_text("new from origin\n", encoding="utf-8")
    _git(contrib_main, "add", "upstream.txt")
    _git(contrib_main, "commit", "-m", "Upstream advance")
    _git(contrib_main, "push", "origin", "main")
    remote_main_sha = _git(contrib_main, "rev-parse", "HEAD")

    mgr = GitWorktreeManager(tmp_path / "worktrees_main")
    res = mgr.resolve_base_ref(local_main, requested_base_ref=None, fetch=True)
    assert res.fetched is True
    assert res.default_branch == "main"
    assert res.target_ref == "origin/main"
    assert res.resolved_sha == remote_main_sha
    assert res.resolved_sha != local_initial_sha

    res_auto = mgr.resolve_base_ref(local_main, requested_base_ref="AUTO", fetch=False)
    assert res_auto.resolved_sha == remote_main_sha

    res_explicit = mgr.resolve_base_ref(
        local_main,
        requested_base_ref=local_initial_sha,
        fetch=False,
    )
    assert res_explicit.target_ref == local_initial_sha
    assert res_explicit.resolved_sha == local_initial_sha

    # Also verify origin/master detection when default_branch is None and no main branch exists
    _, local_master, contrib_master = _setup_bare_remote(
        tmp_path / "case_master", default_branch="master"
    )
    (contrib_master / "master_up.txt").write_text("master update\n", encoding="utf-8")
    _git(contrib_master, "add", "master_up.txt")
    _git(contrib_master, "commit", "-m", "Master advance")
    _git(contrib_master, "push", "origin", "master")
    remote_master_sha = _git(contrib_master, "rev-parse", "HEAD")

    mgr_master = GitWorktreeManager(tmp_path / "worktrees_master")
    res_master = mgr_master.resolve_base_ref(local_master, requested_base_ref=None, fetch=True)
    assert res_master.default_branch == "master"
    assert res_master.target_ref == "origin/master"
    assert res_master.resolved_sha == remote_master_sha


def test_merge_remote_default_up_to_date_and_clean_merge(tmp_path: Path) -> None:
    _, local, contrib = _setup_bare_remote(tmp_path)
    mgr = GitWorktreeManager(tmp_path / "worktrees")
    base = mgr.resolve_base_ref(local)
    wt = mgr.create_worktree(local, "task-clean", base_ref=base.resolved_sha)

    # Already up-to-date
    res_up = mgr.merge_remote_default(wt.worktree_path, remote="origin", default_branch="main")
    assert res_up.status == MergeSyncStatus.UP_TO_DATE

    # Worktree commits a change in file A
    (wt.worktree_path / "file_a.txt").write_text("feature work\n", encoding="utf-8")
    _git(wt.worktree_path, "add", "file_a.txt")
    _git(wt.worktree_path, "commit", "-m", "Feature work")

    # Remote advances in file B
    (contrib / "file_b.txt").write_text("upstream work\n", encoding="utf-8")
    _git(contrib, "add", "file_b.txt")
    _git(contrib, "commit", "-m", "Upstream work")
    _git(contrib, "push", "origin", "main")

    res_merged = mgr.merge_remote_default(wt.worktree_path, remote="origin", default_branch="main")
    assert res_merged.status == MergeSyncStatus.MERGED
    assert res_merged.commit_sha is not None
    assert (wt.worktree_path / "file_a.txt").read_text(encoding="utf-8") == "feature work\n"
    assert (wt.worktree_path / "file_b.txt").read_text(encoding="utf-8") == "upstream work\n"

    # Subsequent merge should be UP_TO_DATE
    res_after = mgr.merge_remote_default(wt.worktree_path, remote="origin", default_branch="main")
    assert res_after.status == MergeSyncStatus.UP_TO_DATE


def test_merge_conflict_complete_merge_validation_and_abort_merge(tmp_path: Path) -> None:
    _, local, contrib = _setup_bare_remote(tmp_path)
    mgr = GitWorktreeManager(tmp_path / "worktrees")
    wt = mgr.create_worktree(local, "task-conflict", base_ref="HEAD")

    # Both sides modify README.md differently
    (wt.worktree_path / "README.md").write_text("# Task Version\n", encoding="utf-8")
    _git(wt.worktree_path, "add", "README.md")
    _git(wt.worktree_path, "commit", "-m", "Task README change")
    pre_merge_sha = _git(wt.worktree_path, "rev-parse", "HEAD")

    (contrib / "README.md").write_text("# Upstream Version\n", encoding="utf-8")
    _git(contrib, "add", "README.md")
    _git(contrib, "commit", "-m", "Upstream README change")
    _git(contrib, "push", "origin", "main")

    conflict_res = mgr.merge_remote_default(
        wt.worktree_path, remote="origin", default_branch="main"
    )
    assert conflict_res.status == MergeSyncStatus.CONFLICT
    assert conflict_res.conflicted_files == ("README.md",)
    assert (wt.worktree_path / ".git").exists()

    # Cannot complete while unmerged
    with pytest.raises(WorktreeSyncError):
        mgr.complete_merge(wt.worktree_path, conflicted_files=conflict_res.conflicted_files)

    # Even if staged (`git add`) while markers remain in file, complete_merge must reject!
    (wt.worktree_path / "README.md").write_text(
        "<<<<<<< HEAD\n# Task Version\n=======\n# Upstream Version\n>>>>>>> origin/main\n",
        encoding="utf-8",
    )
    _git(wt.worktree_path, "add", "README.md")
    with pytest.raises(WorktreeSyncError):
        mgr.complete_merge(wt.worktree_path, conflicted_files=conflict_res.conflicted_files)

    # Abort merge restores clean state and removes MERGE_HEAD
    mgr.abort_merge(wt.worktree_path)
    assert _git(wt.worktree_path, "rev-parse", "HEAD") == pre_merge_sha
    assert not mgr.is_worktree_dirty(wt.worktree_path)
    merge_head_check = subprocess.run(
        ["git", "rev-parse", "--verify", "MERGE_HEAD"],
        cwd=wt.worktree_path,
        capture_output=True,
    )
    assert merge_head_check.returncode != 0

    # Re-trigger conflict, resolve cleanly, stage, and complete_merge commits it
    conflict_res2 = mgr.merge_remote_default(
        wt.worktree_path, remote="origin", default_branch="main"
    )
    assert conflict_res2.status == MergeSyncStatus.CONFLICT
    (wt.worktree_path / "README.md").write_text("# Merged Version\n", encoding="utf-8")
    _git(wt.worktree_path, "add", "README.md")
    merged_sha = mgr.complete_merge(
        wt.worktree_path,
        conflicted_files=conflict_res2.conflicted_files,
        message="Resolve README conflict",
    )
    assert merged_sha != pre_merge_sha
    assert not mgr.is_worktree_dirty(wt.worktree_path)


def test_is_worktree_dirty_prune_metadata_and_invalid_ref_tokens(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    mgr = GitWorktreeManager(tmp_path / "worktrees")
    wt = mgr.create_worktree(repo, "task-dirty")

    assert mgr.is_worktree_dirty(wt.worktree_path) is False
    (wt.worktree_path / "untracked.txt").write_text("dirty\n", encoding="utf-8")
    assert mgr.is_worktree_dirty(wt.worktree_path) is True

    # Delete worktree directory manually and verify prune_metadata cleans stale admin dir
    shutil.rmtree(wt.worktree_path)
    mgr.prune_metadata(repo)
    listed = mgr.list_worktrees(repo)
    assert all(item.task_id != "task-dirty" for item in listed)

    with pytest.raises(WorktreeSyncError):
        mgr.resolve_base_ref(repo, remote="-origin")
    with pytest.raises(WorktreeSyncError):
        mgr.resolve_base_ref(repo, default_branch="bad..branch")


def test_sync_repo_fast_forward_fetches_updates_clean_repo_and_handles_no_remote(
    tmp_path: Path,
) -> None:
    no_remote = tmp_path / "no_remote"
    _init_repo(no_remote)
    mgr = GitWorktreeManager(tmp_path / "worktrees")

    res_no_remote = mgr.sync_repo_fast_forward(no_remote)
    assert res_no_remote.status == FastForwardSyncStatus.SKIPPED_NO_REMOTE
    assert res_no_remote.fetched is False

    _, local, contrib = _setup_bare_remote(tmp_path / "with_remote", default_branch="main")
    initial_sha = _git(local, "rev-parse", "HEAD")

    (contrib / "fresh.txt").write_text("from origin\n", encoding="utf-8")
    _git(contrib, "add", "fresh.txt")
    _git(contrib, "commit", "-m", "Upstream commit")
    _git(contrib, "push", "origin", "main")
    remote_sha = _git(contrib, "rev-parse", "HEAD")

    res_ff = mgr.sync_repo_fast_forward(local)
    assert res_ff.status == FastForwardSyncStatus.FAST_FORWARDED
    assert res_ff.fetched is True
    assert res_ff.target_ref == "origin/main"
    assert res_ff.previous_sha == initial_sha
    assert res_ff.resolved_sha == remote_sha
    assert _git(local, "rev-parse", "HEAD") == remote_sha
    assert (local / "fresh.txt").read_text(encoding="utf-8") == "from origin\n"

    res_up_to_date = mgr.sync_repo_fast_forward(local)
    assert res_up_to_date.status == FastForwardSyncStatus.UP_TO_DATE
    assert res_up_to_date.resolved_sha == remote_sha


def test_sync_repo_fast_forward_skips_dirty_diverged_and_branch_mismatch(
    tmp_path: Path,
) -> None:
    _, local, contrib = _setup_bare_remote(tmp_path / "dirty_case", default_branch="master")
    mgr = GitWorktreeManager(tmp_path / "worktrees")
    initial_sha = _git(local, "rev-parse", "HEAD")

    # Upstream advances on master
    (contrib / "upstream.txt").write_text("v2\n", encoding="utf-8")
    _git(contrib, "add", "upstream.txt")
    _git(contrib, "commit", "-m", "Upstream v2")
    _git(contrib, "push", "origin", "master")
    remote_sha = _git(contrib, "rev-parse", "HEAD")

    # 1. Dirty untracked file -> SKIPPED_DIRTY, HEAD unchanged
    (local / "local_notes.txt").write_text("keep me\n", encoding="utf-8")
    res_dirty = mgr.sync_repo_fast_forward(local)
    assert res_dirty.status == FastForwardSyncStatus.SKIPPED_DIRTY
    assert _git(local, "rev-parse", "HEAD") == initial_sha
    assert (local / "local_notes.txt").read_text(encoding="utf-8") == "keep me\n"
    assert not (local / "upstream.txt").exists()

    # Clean untracked, modify tracked file -> SKIPPED_DIRTY
    (local / "local_notes.txt").unlink()
    (local / "README.md").write_text("# Modified locally\n", encoding="utf-8")
    res_dirty_tracked = mgr.sync_repo_fast_forward(local)
    assert res_dirty_tracked.status == FastForwardSyncStatus.SKIPPED_DIRTY
    assert (local / "README.md").read_text(encoding="utf-8") == "# Modified locally\n"

    # Restore tracked file and check branch mismatch (other branch & detached HEAD)
    _git(local, "checkout", "--", "README.md")
    _git(local, "checkout", "-b", "feature-wip")
    res_mismatch = mgr.sync_repo_fast_forward(local)
    assert res_mismatch.status == FastForwardSyncStatus.SKIPPED_BRANCH_MISMATCH
    assert _git(local, "rev-parse", "--abbrev-ref", "HEAD") == "feature-wip"

    _git(local, "checkout", "--detach", initial_sha)
    res_detached = mgr.sync_repo_fast_forward(local)
    assert res_detached.status == FastForwardSyncStatus.SKIPPED_BRANCH_MISMATCH

    # Switch back to master, add local diverged commit -> SKIPPED_NON_FAST_FORWARD
    _git(local, "checkout", "master")
    (local / "local_only.txt").write_text("diverged\n", encoding="utf-8")
    _git(local, "add", "local_only.txt")
    _git(local, "commit", "-m", "Local diverged commit")
    diverged_sha = _git(local, "rev-parse", "HEAD")

    res_diverged = mgr.sync_repo_fast_forward(local)
    assert res_diverged.status == FastForwardSyncStatus.SKIPPED_NON_FAST_FORWARD
    assert res_diverged.fetched is True
    assert _git(local, "rev-parse", "HEAD") == diverged_sha

    # Reset local master back to initial_sha -> now fast-forwards cleanly to origin/master
    _git(local, "reset", "--hard", initial_sha)
    res_ff = mgr.sync_repo_fast_forward(local)
    assert res_ff.status == FastForwardSyncStatus.FAST_FORWARDED
    assert res_ff.resolved_sha == remote_sha
    assert (local / "upstream.txt").read_text(encoding="utf-8") == "v2\n"

    with pytest.raises(WorktreeSyncError):
        mgr.sync_repo_fast_forward(local, remote="-origin")
    with pytest.raises(WorktreeSyncError):
        mgr.sync_repo_fast_forward(local, default_branch="bad..branch")
