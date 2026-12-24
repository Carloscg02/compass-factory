"""Continuous concurrency=1 worker engine for Compass Factory."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

from compass_factory.core.issue_triggers import IssueTriggerService
from compass_factory.core.models import (
    FactoryConfig,
    TaskRecord,
    TaskStatus,
    WorkerRunSummary,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.ports.task_store import TaskStorePort


def _deduplicate_repos(repos: Sequence[Path]) -> tuple[Path, ...]:
    seen: set[Path] = set()
    unique: list[Path] = []
    for repo in repos:
        resolved = repo.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return tuple(unique)


class FactoryWorker:
    """Queue-polling concurrency=1 worker with crash recovery and graceful shutdown."""

    def __init__(
        self,
        store: TaskStorePort,
        orchestrator: SddPipelineOrchestrator,
        config_resolver: Callable[[Path], FactoryConfig],
        *,
        issue_trigger_service: IssueTriggerService | None = None,
        issue_poll_repos: Sequence[Path] = (),
        on_issue_sync_error: Callable[[Path, Exception], None] | None = None,
    ) -> None:
        self._store = store
        self._orchestrator = orchestrator
        self._config_resolver = config_resolver
        self._issue_trigger_service = issue_trigger_service
        self._issue_poll_repos = _deduplicate_repos(issue_poll_repos)
        self._on_issue_sync_error = on_issue_sync_error

    def _poll_issues_once(self) -> int:
        if self._issue_trigger_service is None:
            return 0
        enqueued_count = 0
        for repo_path in self._issue_poll_repos:
            try:
                cfg = self._config_resolver(repo_path)
                report = self._issue_trigger_service.sync_repo(repo_path, cfg)
                enqueued_count += report.enqueued
            except Exception as exc:
                if self._on_issue_sync_error is not None:
                    self._on_issue_sync_error(repo_path, exc)
                continue
        return enqueued_count

    def run_once(
        self,
        *,
        now_iso: str | None = None,
        base_ref: str | None = None,
        auto_commit: bool = True,
    ) -> TaskRecord | None:
        """Claim and execute at most one runnable task from the queue."""
        def autonomous_config(repo: Path) -> FactoryConfig:
            cfg = self._config_resolver(repo)
            return replace(cfg, budget=replace(cfg.budget, require_call_limits=True))

        return self._orchestrator.run_next_from_queue(
            now_iso=now_iso,
            base_ref=base_ref,
            auto_commit=auto_commit,
            config_resolver=autonomous_config,
        )

    def run_loop(
        self,
        *,
        poll_interval_sec: float = 5.0,
        max_tasks: int | None = None,
        max_cycles: int | None = None,
        recover_on_start: bool = True,
        poll_issues: bool = False,
        base_ref: str | None = None,
        auto_commit: bool = True,
        stop_requested: Callable[[], bool] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> WorkerRunSummary:
        """Run the polling loop until stop_requested, max_tasks, or max_cycles is reached."""
        recovered_tasks = (
            len(self._store.recover_stale_running_tasks()) if recover_on_start else 0
        )

        processed_tasks = 0
        completed_tasks = 0
        failed_tasks = 0
        paused_tasks = 0
        awaiting_approval_tasks = 0
        idle_cycles = 0
        issues_enqueued = 0
        stopped_by_signal = False
        last_task_id: str | None = None
        cycles = 0

        while True:
            if stop_requested is not None and stop_requested():
                stopped_by_signal = True
                break
            if max_tasks is not None and processed_tasks >= max_tasks:
                break
            if max_cycles is not None and cycles >= max_cycles:
                break

            cycles += 1
            if poll_issues:
                issues_enqueued += self._poll_issues_once()
            task = self.run_once(base_ref=base_ref, auto_commit=auto_commit)
            if task is not None:
                processed_tasks += 1
                last_task_id = task.task_id
                if task.status == TaskStatus.COMPLETED:
                    completed_tasks += 1
                elif task.status == TaskStatus.FAILED:
                    failed_tasks += 1
                elif task.status == TaskStatus.PAUSED_COOLDOWN:
                    paused_tasks += 1
                elif task.status == TaskStatus.AWAITING_APPROVAL:
                    awaiting_approval_tasks += 1
                continue

            idle_cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            if stop_requested is not None and stop_requested():
                stopped_by_signal = True
                break
            sleep_fn(poll_interval_sec)

        return WorkerRunSummary(
            recovered_tasks=recovered_tasks,
            processed_tasks=processed_tasks,
            completed_tasks=completed_tasks,
            failed_tasks=failed_tasks,
            paused_tasks=paused_tasks,
            awaiting_approval_tasks=awaiting_approval_tasks,
            idle_cycles=idle_cycles,
            stopped_by_signal=stopped_by_signal,
            last_task_id=last_task_id,
            issues_enqueued=issues_enqueued,
        )
