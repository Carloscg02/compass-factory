"""Port protocol for isolated Git worktree lifecycle management."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from compass_factory.core.models import WorktreeInfo, WorktreeSnapshot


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
