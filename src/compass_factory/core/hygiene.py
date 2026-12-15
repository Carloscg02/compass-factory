"""Pure domain worktree hygiene service protecting active and dirty worktrees."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from compass_factory.core.models import (
    PruneItem,
    PruneReport,
    TaskRecord,
    TaskStatus,
    WorktreeInfo,
)
from compass_factory.ports.artifact_store import ArtifactStorePort
from compass_factory.ports.task_store import TaskStorePort
from compass_factory.ports.worktree_manager import WorktreeManagerPort

_ACTIVE_STATUSES: frozenset[TaskStatus] = frozenset(
    {
        TaskStatus.QUEUED,
        TaskStatus.RUNNING,
        TaskStatus.PAUSED_COOLDOWN,
        TaskStatus.AWAITING_APPROVAL,
    }
)


def _parse_iso_utc(value: str) -> datetime:
    """Parse an ISO-8601 timestamp into a UTC-aware datetime."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


class WorktreeHygieneService:
    """Governed worktree pruning service operating strictly through ports."""

    def __init__(
        self,
        store: TaskStorePort,
        worktree_manager: WorktreeManagerPort,
        artifact_store: ArtifactStorePort | None = None,
    ) -> None:
        self._store = store
        self._worktree_manager = worktree_manager
        self._artifact_store = artifact_store

    def _evaluate_candidate(
        self,
        wt: WorktreeInfo,
        task: TaskRecord | None,
        *,
        retention_days: int,
        cutoff: datetime,
        include_orphans: bool,
        force_dirty: bool,
    ) -> tuple[bool, str]:
        """Return (should_prune, reason) enforcing strict safety invariants."""
        if task is not None and task.status in _ACTIVE_STATUSES:
            return False, "active_task"

        if task is None:
            if not include_orphans:
                return False, "orphan_worktree"
            if not force_dirty and self._worktree_manager.is_worktree_dirty(wt.worktree_path):
                return False, "dirty_worktree"
            return True, "orphan"

        if retention_days > 0 and _parse_iso_utc(task.updated_at) >= cutoff:
            return False, "within_retention"

        if task.status == TaskStatus.FAILED and not force_dirty:
            if task.parked_at:
                return False, "parked_task"
            return False, "recoverable_failed"

        if (
            task.status == TaskStatus.COMPLETED
            and not force_dirty
            and self._worktree_manager.is_worktree_dirty(wt.worktree_path)
        ):
            return False, "dirty_worktree"

        return True, f"terminal_{task.status.value.lower()}"

    def prune(
        self,
        repo_paths: Sequence[Path],
        *,
        retention_days: int = 7,
        dry_run: bool = False,
        delete_branches: bool = False,
        include_orphans: bool = False,
        force_dirty: bool = False,
        now: datetime | None = None,
        prune_artifacts: bool = True,
        artifact_retention_days: int | None = None,
    ) -> PruneReport:
        """Scan repositories and safely prune eligible terminal/orphan worktrees."""
        if retention_days < 0:
            raise ValueError("retention_days must be >= 0.")
        effective_artifact_retention = (
            retention_days if artifact_retention_days is None else artifact_retention_days
        )
        if effective_artifact_retention < 0:
            raise ValueError("artifact_retention_days must be >= 0.")

        if now is None:
            effective_now = datetime.now(UTC)
        elif now.tzinfo is None:
            effective_now = now.replace(tzinfo=UTC)
        else:
            effective_now = now.astimezone(UTC)

        cutoff = effective_now - timedelta(days=retention_days)
        tasks_by_id = {task.task_id: task for task in self._store.list_tasks(limit=10_000)}

        scanned = 0
        pruned = 0
        skipped = 0
        errors = 0
        items: list[PruneItem] = []

        seen_repos: set[Path] = set()
        for raw_repo in repo_paths:
            resolved_repo = raw_repo.resolve()
            if resolved_repo in seen_repos:
                continue
            seen_repos.add(resolved_repo)

            for wt in self._worktree_manager.list_worktrees(resolved_repo):
                scanned += 1
                task = tasks_by_id.get(wt.task_id)
                item_task_id = wt.task_id if task is not None else None
                try:
                    eligible, reason = self._evaluate_candidate(
                        wt,
                        task,
                        retention_days=retention_days,
                        cutoff=cutoff,
                        include_orphans=include_orphans,
                        force_dirty=force_dirty,
                    )
                except Exception as exc:
                    errors += 1
                    items.append(
                        PruneItem(
                            task_id=item_task_id,
                            worktree_path=str(wt.worktree_path),
                            branch_name=wt.branch_name,
                            action="error",
                            reason=str(exc),
                        )
                    )
                    continue

                if not eligible:
                    skipped += 1
                    items.append(
                        PruneItem(
                            task_id=item_task_id,
                            worktree_path=str(wt.worktree_path),
                            branch_name=wt.branch_name,
                            action="skipped",
                            reason=reason,
                        )
                    )
                    continue

                if dry_run:
                    pruned += 1
                    items.append(
                        PruneItem(
                            task_id=item_task_id,
                            worktree_path=str(wt.worktree_path),
                            branch_name=wt.branch_name,
                            action="would_prune",
                            reason=reason,
                        )
                    )
                    continue

                try:
                    self._worktree_manager.remove_worktree(
                        resolved_repo,
                        wt.worktree_path,
                        delete_branch=delete_branches,
                    )
                except Exception as exc:
                    errors += 1
                    items.append(
                        PruneItem(
                            task_id=item_task_id,
                            worktree_path=str(wt.worktree_path),
                            branch_name=wt.branch_name,
                            action="error",
                            reason=str(exc),
                        )
                    )
                    continue

                pruned += 1
                items.append(
                    PruneItem(
                        task_id=item_task_id,
                        worktree_path=str(wt.worktree_path),
                        branch_name=wt.branch_name,
                        action="pruned",
                        reason=reason,
                    )
                )

            if not dry_run:
                try:
                    self._worktree_manager.prune_metadata(resolved_repo)
                except Exception:
                    errors += 1

        artifacts_pruned = 0
        artifacts_bytes_freed = 0
        if self._artifact_store is not None and prune_artifacts:
            artifact_cutoff = effective_now - timedelta(days=effective_artifact_retention)
            for art_task_id in self._artifact_store.list_task_ids():
                task = tasks_by_id.get(art_task_id)
                if task is not None and task.status in _ACTIVE_STATUSES:
                    continue
                if (
                    task is not None
                    and task.status == TaskStatus.FAILED
                    and not force_dirty
                    and (
                        task.parked_at is not None
                        or (task.worktree_path is not None and Path(task.worktree_path).exists())
                    )
                ):
                    continue
                if task is None:
                    if not include_orphans:
                        continue
                elif (
                    effective_artifact_retention > 0
                    and _parse_iso_utc(task.updated_at) >= artifact_cutoff
                ):
                    continue

                try:
                    if dry_run:
                        artifacts_bytes_freed += self._artifact_store.measure_task_artifacts_bytes(
                            art_task_id
                        )
                        artifacts_pruned += 1
                    else:
                        deleted, freed = self._artifact_store.delete_task_artifacts(art_task_id)
                        if deleted:
                            artifacts_pruned += 1
                            artifacts_bytes_freed += freed
                except Exception:
                    errors += 1

        return PruneReport(
            scanned=scanned,
            pruned=pruned,
            skipped=skipped,
            errors=errors,
            dry_run=dry_run,
            items=tuple(items),
            artifacts_pruned=artifacts_pruned,
            artifacts_bytes_freed=artifacts_bytes_freed,
        )
