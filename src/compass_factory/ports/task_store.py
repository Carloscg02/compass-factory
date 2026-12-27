"""Port protocol for persistent task queue and step execution tracking."""

from __future__ import annotations

from typing import Protocol

from compass_factory.core.call_budget import CallLedger
from compass_factory.core.models import (
    UNSET,
    BacklogItemRecord,
    DiscoverySessionRecord,
    StepRunInput,
    StepRunOutput,
    StepRunRecord,
    TaskRecord,
    TaskStatus,
    WorkflowMetricsSummary,
    _UnsetType,
)


class TaskStorePort(CallLedger, Protocol):
    """Contract for transactional task queue and step run persistence."""

    def initialize(self) -> None:
        """Create database schema and configure concurrency pragmas."""
        ...

    def create_task(
        self,
        task_id: str,
        repo_path: str,
        title: str,
        initial_stage: str = "spec",
        *,
        context_brief: str | None = None,
        pause_after_spec: bool = False,
        depends_on_task_id: str | None = None,
        workflow_name: str = "sdd",
        model_preset: str | None = None,
        role_overrides_json: str | None = None,
        source_issue_number: int | None = None,
        source_issue_url: str | None = None,
        origin_item: BacklogItemRecord | None = None,
        origin_session: DiscoverySessionRecord | None = None,
        allow_confirmed_reuse: bool = True,
        contract_json: str | None = None,
        enable_refuter: bool = False,
    ) -> TaskRecord:
        """Insert a new task in QUEUED status."""
        ...

    def list_dependent_tasks(self, parent_task_id: str) -> list[TaskRecord]:
        """List tasks whose depends_on_task_id equals parent_task_id."""
        ...

    def get_task(self, task_id: str) -> TaskRecord | None:
        """Fetch a task by id or return None."""
        ...

    def get_task_by_source_issue(self, repo_path: str, issue_number: int) -> TaskRecord | None:
        """Fetch a task linked to (repo_path, issue_number) or return None."""
        ...

    def list_tasks(
        self,
        status: TaskStatus | None = None,
        limit: int = 50,
        *,
        repo_path: str | None = None,
        order_by_updated: bool = False,
    ) -> list[TaskRecord]:
        """List tasks optionally filtered by TaskStatus and/or repo_path."""
        ...

    def transition_task(
        self,
        task_id: str,
        target_status: TaskStatus,
        current_stage: str | None = None,
        error: str | None = None,
        worktree_path: str | None = None,
        branch_name: str | None = None,
        pr_url: str | None = None,
        pending_decision_json: str | None = None,
    ) -> TaskRecord:
        """Validate and persist a task status transition."""
        ...

    def pause_for_cooldown(
        self,
        task_id: str,
        retry_after: str,
        reason: str | None = None,
    ) -> TaskRecord:
        """Transition a RUNNING task to PAUSED_COOLDOWN keeping its current stage."""
        ...

    def resume_from_cooldown(self, task_id: str) -> TaskRecord:
        """Resume a PAUSED_COOLDOWN task back to RUNNING at its saved stage."""
        ...

    def claim_next_runnable_task(self, now_iso: str | None = None) -> TaskRecord | None:
        """Atomically claim the next expired cooldown task or oldest queued task."""
        ...

    def recover_stale_running_tasks(
        self,
        reason: str = "Worker restarted while task was RUNNING",
        now_iso: str | None = None,
    ) -> list[TaskRecord]:
        """Recover orphaned RUNNING tasks into PAUSED_COOLDOWN for immediate resumption."""
        ...

    def record_step_run(self, task_id: str, step_input: StepRunInput) -> StepRunRecord:
        """Record a pipeline stage execution and accumulate parent task metrics."""
        ...

    def list_step_runs(self, task_id: str) -> list[StepRunRecord]:
        """List recorded stage executions for a task in chronological order."""
        ...

    def get_step_run_output(self, task_id: str, step_id: int) -> StepRunOutput | None:
        """Fetch the full persisted output for one step of a task, or None."""
        ...

    def list_audit_reports(self, task_id: str) -> list[dict]:
        """List persisted audit reports with their authoritative step metadata."""
        ...

    def update_task_progress(
        self,
        task_id: str,
        *,
        current_stage: str | None = None,
        worktree_path: str | None = None,
        branch_name: str | None = None,
        pr_url: str | None = None,
        base_ref: str | None = None,
    ) -> TaskRecord:
        """Update active stage or worktree metadata on a RUNNING task."""
        ...

    def retry_task(
        self,
        task_id: str,
        *,
        target_stage: str,
        step_input: StepRunInput,
        role_overrides_json: str | None | _UnsetType = UNSET,
        verification_evidence_json: str | None | _UnsetType = UNSET,
        retry_state_json: str | None = None,
        worktree_path: str | None | _UnsetType = UNSET,
        branch_name: str | None | _UnsetType = UNSET,
        base_ref: str | None | _UnsetType = UNSET,
        clear_error: bool = True,
    ) -> TaskRecord:
        """Atomically transition a FAILED task to QUEUED and record its retry step_run."""
        ...

    def park_task(
        self,
        task_id: str,
        *,
        reason: str | None = None,
        step_input: StepRunInput | None = None,
    ) -> TaskRecord:
        """Mark a FAILED task as parked/postponed without losing work."""
        ...

    def resolve_task(
        self,
        task_id: str,
        *,
        step_input: StepRunInput,
        pr_url: str | None = None,
        clear_worktree: bool = True,
    ) -> TaskRecord:
        """Atomically transition a FAILED task to COMPLETED and record manual resolution."""
        ...

    def save_verification_evidence(
        self,
        task_id: str,
        evidence_json: str | None,
    ) -> TaskRecord:
        """Persist serialized VerificationEvidence JSON for a task."""
        ...

    def get_runtime_setting(self, scope: str, key: str) -> str | None:
        """Fetch a persisted runtime setting JSON string for (scope, key)."""
        ...

    def set_runtime_setting(self, scope: str, key: str, value_json: str) -> None:
        """Upsert a persisted runtime setting JSON string for (scope, key)."""
        ...

    def delete_runtime_setting(self, scope: str, key: str) -> bool:
        """Delete a persisted runtime setting, returning True if a row was removed."""
        ...

    def list_runtime_settings(self, scope: str | None = None) -> dict[tuple[str, str], str]:
        """List persisted runtime settings as {(scope, key): value_json}."""
        ...

    def get_workflow_metrics(
        self,
        repo_path: str | None = None,
        workflow_name: str | None = None,
    ) -> list[WorkflowMetricsSummary]:
        """Compute comparable workflow execution metrics from tasks and step_runs."""
        ...
