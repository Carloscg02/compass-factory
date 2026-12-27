"""Port protocol for isolated Git worktree lifecycle management."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from compass_factory.core.incremental_review import ReviewDelta
from compass_factory.core.models import (
    FastForwardSyncResult,
    FileDiffDetail,
    GitSyncResult,
    MergeSyncResult,
    RecentCommitsResult,
    RepoIdentity,
    WorktreeInfo,
    WorktreeInspection,
    WorktreeSnapshot,
)


class WorktreeError(RuntimeError):
    """Raised when Git worktree validation, creation, or removal fails."""


class WorktreeSyncError(WorktreeError):
    """Raised when remote Git sync, merge validation, or pruning fails."""


class WorktreeManagerPort(Protocol):
    """Contract for creating, inspecting, snapshotting, and cleaning up task worktrees."""

    def create_worktree(
        self,
        repo_path: Path,
        task_id: str,
        base_ref: str = "HEAD",
        setup_cmd: str = "N/A",
        setup_timeout_sec: int = 300,
    ) -> WorktreeInfo:
        """Create an isolated worktree and optionally run its setup command."""
        ...

    def remove_worktree(
        self,
        repo_path: Path,
        worktree_path: Path,
        delete_branch: bool = False,
    ) -> None:
        """Remove a worktree and optionally delete its associated branch."""
        ...

    def list_worktrees(self, repo_path: Path) -> list[WorktreeInfo]:
        """List active factory worktrees associated with a repository."""
        ...

    def inspect_diff(
        self,
        worktree_path: Path,
        base_ref: str = "HEAD",
    ) -> tuple[tuple[str, ...], int, int]:
        """Return changed files, added lines, and deleted lines relative to base_ref."""
        ...

    def inspect_diff_details(
        self,
        worktree_path: Path,
        base_ref: str = "HEAD",
    ) -> tuple[FileDiffDetail, ...]:
        """Return per-file diff statuses, line counts, and added test content lines."""
        ...

    def capture_unified_diff(
        self,
        worktree_path: Path,
        base_ref: str = "HEAD",
        max_bytes: int = 512_000,
    ) -> str:
        """Capture a bounded no-color unified diff (tracked + untracked text) vs base_ref."""
        ...

    def capture_test_diff(
        self,
        worktree_path: Path,
        base_ref: str = "HEAD",
        max_bytes: int = 32_768,
    ) -> str:
        """Capture a bounded unified diff restricted to test files vs base_ref."""
        ...

    def prepare_base_red_checkout(
        self,
        worktree_path: Path,
        base_ref: str,
        test_files: Sequence[str],
    ) -> Path:
        """Create an isolated detached checkout of base_ref with only candidate test_files."""
        ...

    def cleanup_base_red_checkout(
        self,
        worktree_path: Path,
        checkout_path: Path,
    ) -> None:
        """Remove an ephemeral Base-Red checkout and prune Git worktree metadata."""
        ...

    def candidate_digest(self, worktree_path: Path) -> str:
        """Fingerprint the current source files, including untracked additions."""
        ...

    def committed_content(
        self, worktree_path: Path, paths: Sequence[str], *, base_ref: str = "HEAD"
    ) -> dict[str, str]:
        """Identity of each path in a revision, empty when it does not exist there."""
        ...

    def snapshot_tree(self, worktree_path: Path) -> str:
        """Store the current files as a tree that a later review can be compared with."""
        ...

    def tree_delta(
        self,
        worktree_path: Path,
        old: str,
        new: str,
        *,
        synced: tuple[str, str] | None = None,
    ) -> ReviewDelta:
        """Difference between two recorded trees.

        `synced` holds the main branch each tree was built on. Files that only that branch
        changed are left out.
        """
        ...

    def capture_snapshot(self, worktree_path: Path) -> WorktreeSnapshot:
        """Capture tracked and untracked worktree files prior to a read-only stage."""
        ...

    def restore_snapshot(
        self,
        worktree_path: Path,
        snapshot: WorktreeSnapshot,
    ) -> tuple[str, ...]:
        """Restore worktree files to snapshot state and return violated relative paths."""
        ...

    def commit_changes(self, worktree_path: Path, message: str) -> str | None:
        """Stage and commit pending worktree changes, returning commit SHA or None."""
        ...

    def resolve_base_ref(
        self,
        repo_path: Path,
        requested_base_ref: str | None = None,
        remote: str = "origin",
        default_branch: str | None = None,
        fetch: bool = True,
        timeout_sec: int = 120,
    ) -> GitSyncResult:
        """Fetch remote (if configured) and resolve the effective base SHA for a new worktree."""
        ...

    def merge_remote_default(
        self,
        worktree_path: Path,
        remote: str = "origin",
        default_branch: str | None = None,
        fetch: bool = True,
        timeout_sec: int = 120,
    ) -> MergeSyncResult:
        """Merge remote default branch into the worktree using `git merge --no-edit`."""
        ...

    def sync_repo_fast_forward(
        self,
        repo_path: Path,
        remote: str = "origin",
        default_branch: str | None = None,
        fetch: bool = True,
        timeout_sec: int = 120,
    ) -> FastForwardSyncResult:
        """Safely fetch and fast-forward repo_path when the working tree is clean."""
        ...

    def list_recent_commits(
        self,
        repo_path: Path,
        *,
        ref: str | None = None,
        remote: str = "origin",
        default_branch: str | None = None,
        limit: int = 8,
    ) -> RecentCommitsResult:
        """Read a bounded read-only git log summary for ref or remote default branch."""
        ...

    def complete_merge(
        self,
        worktree_path: Path,
        conflicted_files: tuple[str, ...] = (),
        message: str | None = None,
    ) -> str:
        """Verify zero unmerged files/conflict markers, stage, and commit an active merge."""
        ...

    def abort_merge(self, worktree_path: Path) -> None:
        """Abort an active merge in the worktree (no-op if no merge is active)."""
        ...

    def is_worktree_dirty(self, worktree_path: Path) -> bool:
        """Return True when the worktree has uncommitted tracked or untracked changes."""
        ...

    def prune_metadata(self, repo_path: Path) -> None:
        """Prune stale Git worktree administrative metadata (`git worktree prune`)."""
        ...

    def inspect_worktree_state(
        self,
        repo_path: Path,
        worktree_path: Path | None,
        branch_name: str | None,
        base_ref: str | None = None,
    ) -> WorktreeInspection:
        """Inspect worktree availability, branch/repo correspondence, base ref, and changes."""
        ...

    def reattach_worktree(
        self,
        repo_path: Path,
        task_id: str,
        branch_name: str,
        worktree_path: Path | None = None,
    ) -> WorktreeInfo:
        """Attach a worktree to an existing task branch without overwriting prior commits."""
        ...

    def resolve_commit_ref(
        self,
        repo_path: Path,
        commit_ref: str,
    ) -> tuple[str, str | None]:
        """Verify commit_ref resolves to a Git commit SHA and optional browse URL."""
        ...

    def inspect_repo_identity(
        self,
        repo_path: Path,
        worktree_path: Path | None = None,
        remote: str = "origin",
        existing_pr_url: str | None = None,
    ) -> RepoIdentity:
        """Resolve canonical repository/worktree identity and markers without mutating Git."""
        ...
