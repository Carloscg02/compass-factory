"""Pure domain service for idempotent GitHub Issue -> Factory task triggering."""

from __future__ import annotations

import hashlib
from pathlib import Path

from compass_factory.core.fsm import DuplicateIssueTaskError
from compass_factory.core.models import (
    FactoryConfig,
    GitHubIssue,
    IssueSyncItem,
    IssueSyncReport,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.ports.issue_tracker import IssueTrackerError, IssueTrackerPort
from compass_factory.ports.task_store import TaskStorePort


def build_issue_task_id(repo_path: Path, issue_number: int) -> str:
    """Build a deterministic, branch-safe task_id scoped by repository path and issue number."""
    digest = hashlib.sha256(str(repo_path.resolve()).encode("utf-8")).hexdigest()[:6]
    return f"issue-{issue_number}-{digest}"


def build_issue_task_title(issue: GitHubIssue) -> str:
    """Format a concise task title from a GitHubIssue."""
    cleaned = " ".join(issue.title.split())
    return f"Issue #{issue.number}: {cleaned}" if cleaned else f"Issue #{issue.number}"


def build_issue_context_brief(issue: GitHubIssue) -> str:
    """Render a compact Markdown context brief from a GitHubIssue."""
    labels_text = ", ".join(issue.labels) if issue.labels else "none"
    body_text = issue.body.strip() or "(no description)"
    lines = [
        f"Source GitHub Issue: #{issue.number}",
        f"Title: {' '.join(issue.title.split())}",
        f"URL: {issue.url or 'N/A'}",
        f"Author: {issue.author or 'unknown'}",
        f"Labels: {labels_text}",
        "",
        "Issue Description:",
        body_text,
    ]
    return "\n".join(lines)


class IssueTriggerService:
    """Pure domain orchestrator syncing labeled open issues into the SQLite task queue."""

    def __init__(
        self,
        tracker: IssueTrackerPort,
        store: TaskStorePort,
        orchestrator: SddPipelineOrchestrator,
    ) -> None:
        self._tracker = tracker
        self._store = store
        self._orchestrator = orchestrator

    def sync_repo(
        self,
        repo_path: Path,
        config: FactoryConfig,
        *,
        dry_run: bool = False,
    ) -> IssueSyncReport:
        """Poll open issues with trigger_label and idempotently enqueue one task per issue."""
        resolved_repo = repo_path.resolve()
        repo_key = str(resolved_repo)
        issues_cfg = config.issues

        issues = self._tracker.list_open_issues(
            resolved_repo,
            label=issues_cfg.trigger_label,
            limit=issues_cfg.limit,
        )

        queued_label_lower = issues_cfg.queued_label.strip().lower()
        trigger_label_lower = issues_cfg.trigger_label.strip().lower()

        items: list[IssueSyncItem] = []
        enqueued = 0
        skipped_duplicate = 0
        skipped_already_queued = 0
        would_enqueue = 0
        errors = 0

        for issue in issues:
            existing = self._store.get_task_by_source_issue(repo_key, issue.number)
            if existing is not None:
                skipped_duplicate += 1
                items.append(
                    IssueSyncItem(
                        issue_number=issue.number,
                        issue_title=issue.title,
                        issue_url=issue.url,
                        action="skipped_duplicate",
                        task_id=existing.task_id,
                        reason="already enqueued in SQLite",
                    )
                )
                continue

            labels_lower = {lbl.strip().lower() for lbl in issue.labels}
            if queued_label_lower in labels_lower:
                skipped_already_queued += 1
                items.append(
                    IssueSyncItem(
                        issue_number=issue.number,
                        issue_title=issue.title,
                        issue_url=issue.url,
                        action="skipped_already_queued",
                        task_id=None,
                        reason=f"already has label '{issues_cfg.queued_label}'",
                    )
                )
                continue

            candidate_task_id = build_issue_task_id(resolved_repo, issue.number)
            if dry_run:
                would_enqueue += 1
                items.append(
                    IssueSyncItem(
                        issue_number=issue.number,
                        issue_title=issue.title,
                        issue_url=issue.url,
                        action="would_enqueue",
                        task_id=candidate_task_id,
                        reason="eligible for enqueue",
                    )
                )
                continue

            try:
                task = self._orchestrator.enqueue_task(
                    repo_path=resolved_repo,
                    title=build_issue_task_title(issue),
                    config=config,
                    task_id=candidate_task_id,
                    context_brief=build_issue_context_brief(issue),
                    pause_after_spec=issues_cfg.pause_after_spec,
                    workflow_name=issues_cfg.workflow,
                    source_issue_number=issue.number,
                    source_issue_url=issue.url or None,
                )
            except DuplicateIssueTaskError:
                existing_after = self._store.get_task_by_source_issue(repo_key, issue.number)
                skipped_duplicate += 1
                items.append(
                    IssueSyncItem(
                        issue_number=issue.number,
                        issue_title=issue.title,
                        issue_url=issue.url,
                        action="skipped_duplicate",
                        task_id=existing_after.task_id if existing_after else candidate_task_id,
                        reason="already enqueued in SQLite",
                    )
                )
                continue

            enqueued += 1
            reason = "enqueued"
            try:
                remove_labels = (
                    (issues_cfg.trigger_label,)
                    if (
                        issues_cfg.remove_trigger_label
                        and trigger_label_lower != queued_label_lower
                    )
                    else ()
                )
                self._tracker.update_labels(
                    resolved_repo,
                    issue.number,
                    add_labels=(issues_cfg.queued_label,),
                    remove_labels=remove_labels,
                )
                if issues_cfg.comment_on_enqueue:
                    self._tracker.add_comment(
                        resolved_repo,
                        issue.number,
                        (
                            f"Enqueued in Compass Factory as task `{task.task_id}` "
                            f"(workflow: `{task.workflow_name}`)."
                        ),
                    )
            except IssueTrackerError as exc:
                errors += 1
                reason = f"enqueued with tracker warning: {exc}"

            items.append(
                IssueSyncItem(
                    issue_number=issue.number,
                    issue_title=issue.title,
                    issue_url=issue.url,
                    action="enqueued",
                    task_id=task.task_id,
                    reason=reason,
                )
            )

        return IssueSyncReport(
            repo_path=repo_key,
            trigger_label=issues_cfg.trigger_label,
            scanned=len(issues),
            enqueued=enqueued,
            skipped_duplicate=skipped_duplicate,
            skipped_already_queued=skipped_already_queued,
            would_enqueue=would_enqueue,
            errors=errors,
            dry_run=dry_run,
            items=tuple(items),
        )
