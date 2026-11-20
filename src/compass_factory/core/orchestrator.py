"""Pure domain SDD pipeline orchestrator coordinating FSM, runners, checks, and risk gate."""

from __future__ import annotations

import re
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from compass_factory.core.fsm import (
    InvalidPipelineConfigError,
    InvalidStateTransitionError,
    get_first_enabled_stage,
    resolve_next_stage,
    validate_pipeline_stages,
)
from compass_factory.core.models import (
    FactoryConfig,
    PipelineStageConfig,
    RiskLevel,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    StageOutcome,
    StepRunInput,
    TaskRecord,
    TaskStatus,
    WorktreeSnapshot,
)
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.risk_gate import evaluate_risk
from compass_factory.ports.deterministic_checker import DeterministicCheckerPort
from compass_factory.ports.task_store import TaskStorePort
from compass_factory.ports.worktree_manager import WorktreeManagerPort

_DEFAULT_COOLDOWN_SECONDS = 900
_EXPLICIT_VERDICT_RE = re.compile(
    r"VERDICT\s*:\s*(ESCALATE_SPEC|REQUEST_CHANGES|REJECTED|APPROVED)",
    re.IGNORECASE,
)


def parse_audit_outcome(output: str) -> StageOutcome:
    """Parse a read-only audit verdict into a StageOutcome, failing closed."""
    matches = _EXPLICIT_VERDICT_RE.findall(output)
    if matches:
        verdict = matches[-1].upper()
        if verdict == "ESCALATE_SPEC":
            return StageOutcome.ESCALATE
        if verdict in {"REQUEST_CHANGES", "REJECTED"}:
            return StageOutcome.FAILURE
        if verdict == "APPROVED":
            return StageOutcome.SUCCESS

    upper = output.upper()
    if "ESCALATE_SPEC" in upper:
        return StageOutcome.ESCALATE
    if "REQUEST_CHANGES" in upper or "REJECTED" in upper:
        return StageOutcome.FAILURE
    return StageOutcome.FAILURE


def build_stage_prompt(
    stage: PipelineStageConfig,
    task: TaskRecord,
    feedback: str | None = None,
) -> str:
    """Construct a contextual prompt for an AGENT pipeline stage."""
    lines = [
        f"Task ID: {task.task_id}",
        f"Task Title: {task.title}",
        f"Stage: {stage.id}",
        f"Role: {stage.role or 'agent'}",
    ]
    if stage.skills:
        lines.append(f"Skills: {', '.join(stage.skills)}")
    if stage.read_only:
        lines.extend(
            [
                "Constraint: READ-ONLY stage. Do NOT modify, create, or delete any files.",
                (
                    "Finish your review with one explicit line: "
                    "`VERDICT: APPROVED`, `VERDICT: REQUEST_CHANGES`, or `VERDICT: ESCALATE_SPEC`."
                ),
            ]
        )
    elif stage.id == "spec":
        lines.append(
            "Instructions: Analyze the repository and task goal. Outline the design/spec briefly. "
            "Do NOT modify production code or mark tasks as [x] without observed test output."
        )
    elif stage.id == "build":
        lines.append(
            "Instructions: Implement the required changes and tests using TDD (RED -> GREEN). "
            "Run the repository test and lint commands to verify everything passes. "
            "If you update any tasks.md file, every [x] task MUST include a valid "
            "`Prueba Observada:` block with real console output."
        )
    elif stage.id == "consolidate":
        lines.append(
            "Instructions: Update docs/brain/handoff.md (keeping it strictly <= 30 lines) to "
            "reflect the completed task, and ensure all tests and compass check still pass."
        )
    if feedback:
        lines.extend(["", "Previous Stage Feedback / Failure Details:", feedback.strip()])
    return "\n".join(lines)


def _compute_retry_after_iso(retry_after_sec: int | None) -> str:
    """Compute a UTC ISO-8601 timestamp for cooldown resumption."""
    delay = (
        retry_after_sec
        if retry_after_sec is not None and retry_after_sec > 0
        else _DEFAULT_COOLDOWN_SECONDS
    )
    return (datetime.now(UTC) + timedelta(seconds=delay)).isoformat()


def _summarize_text(text: str, limit: int = 400) -> str | None:
    stripped = text.strip()
    if not stripped:
        return None
    if len(stripped) <= limit:
        return stripped
    return f"{stripped[:limit]}..."


class SddPipelineOrchestrator:
    """Queue-first SDD pipeline orchestrator operating strictly through ports."""

    def __init__(
        self,
        store: TaskStorePort,
        worktree_manager: WorktreeManagerPort,
        runner_registry: RunnerRegistry,
        checker: DeterministicCheckerPort,
    ) -> None:
        self._store = store
        self._worktree_manager = worktree_manager
        self._runner_registry = runner_registry
        self._checker = checker

    def enqueue_task(
        self,
        repo_path: Path,
        title: str,
        config: FactoryConfig,
        task_id: str | None = None,
    ) -> TaskRecord:
        """Create a new task in QUEUED status starting at the first enabled stage."""
        first_stage = get_first_enabled_stage(config.stages)
        resolved_id = task_id or f"task-{uuid.uuid4().hex[:10]}"
        return self._store.create_task(
            task_id=resolved_id,
            repo_path=str(repo_path.resolve()),
            title=title,
            initial_stage=first_stage.id,
        )

    def run_next_from_queue(
        self,
        repo_path: Path,
        config: FactoryConfig,
        *,
        now_iso: str | None = None,
        base_ref: str = "HEAD",
        auto_commit: bool = True,
    ) -> TaskRecord | None:
        """Claim the next runnable task (expired cooldown or queued FIFO) and execute it."""
        claimed = self._store.claim_next_runnable_task(now_iso=now_iso)
        if claimed is None:
            return None
        return self.run_task(
            task_id=claimed.task_id,
            repo_path=repo_path,
            config=config,
            base_ref=base_ref,
            auto_commit=auto_commit,
        )

    def run_task(
        self,
        task_id: str,
        repo_path: Path,
        config: FactoryConfig,
        *,
        base_ref: str = "HEAD",
        auto_commit: bool = True,
    ) -> TaskRecord:
        """Execute or resume a task across declarative Level-2 pipeline stages."""
        task = self._activate_task(task_id)
        try:
            validated_stages = validate_pipeline_stages(config.stages)
            worktree_path, branch_name = self._ensure_worktree(
                task=task,
                repo_path=repo_path,
                config=config,
                base_ref=base_ref,
            )
            task = self._store.update_task_progress(
                task_id,
                worktree_path=str(worktree_path),
                branch_name=branch_name,
            )
            return self._execute_stage_loop(
                task=task,
                stages=validated_stages,
                worktree_path=worktree_path,
                config=config,
                base_ref=base_ref,
                auto_commit=auto_commit,
            )
        except Exception as exc:
            latest = self._store.get_task(task_id)
            if latest is not None and latest.status == TaskStatus.RUNNING:
                return self._store.transition_task(
                    task_id,
                    TaskStatus.FAILED,
                    current_stage=latest.current_stage,
                    error=str(exc),
                )
            raise

    def _activate_task(self, task_id: str) -> TaskRecord:
        task = self._store.get_task(task_id)
        if task is None:
            raise LookupError(f"Task '{task_id}' not found.")
        if task.status == TaskStatus.QUEUED:
            return self._store.transition_task(task_id, TaskStatus.RUNNING)
        if task.status == TaskStatus.PAUSED_COOLDOWN:
            return self._store.resume_from_cooldown(task_id)
        if task.status == TaskStatus.RUNNING:
            return task
        raise InvalidStateTransitionError(
            f"Task '{task_id}' cannot run from status {task.status.value}."
        )

    def _ensure_worktree(
        self,
        task: TaskRecord,
        repo_path: Path,
        config: FactoryConfig,
        *,
        base_ref: str,
    ) -> tuple[Path, str]:
        if task.worktree_path:
            existing_path = Path(task.worktree_path)
            if existing_path.is_dir():
                return existing_path, task.branch_name or f"factory/{task.task_id}"

        for existing_wt in self._worktree_manager.list_worktrees(repo_path):
            if existing_wt.task_id == task.task_id and existing_wt.worktree_path.is_dir():
                return existing_wt.worktree_path, existing_wt.branch_name

        created = self._worktree_manager.create_worktree(
            repo_path=repo_path,
            task_id=task.task_id,
            base_ref=base_ref,
            setup_cmd=config.commands.worktree_setup_cmd,
            setup_timeout_sec=config.timeouts.command_timeout_sec,
        )
        return created.worktree_path, created.branch_name

    def _execute_stage_loop(
        self,
        *,
        task: TaskRecord,
        stages: tuple[PipelineStageConfig, ...],
        worktree_path: Path,
        config: FactoryConfig,
        base_ref: str,
        auto_commit: bool,
    ) -> TaskRecord:
        stage_map = {stage.id: stage for stage in stages}
        if task.current_stage not in stage_map:
            raise InvalidPipelineConfigError(
                f"Task '{task.task_id}' current_stage '{task.current_stage}' is not in pipeline."
            )

        prior_steps = self._store.list_step_runs(task.task_id)
        attempt_counts: Counter[str] = Counter(step.stage_id for step in prior_steps)
        failure_counts: Counter[str] = Counter(
            step.stage_id for step in prior_steps if step.status in {"failure", "escalate"}
        )

        current_stage = stage_map[task.current_stage]
        if not current_stage.enabled:
            next_enabled = resolve_next_stage(stages, current_stage.id, StageOutcome.SUCCESS)
            if next_enabled is None:
                return self._finalize_completed(
                    task.task_id, task.title, worktree_path, auto_commit
                )
            current_stage = next_enabled

        feedback: str | None = None
        while True:
            task = self._store.update_task_progress(task.task_id, current_stage=current_stage.id)
            attempt_counts[current_stage.id] += 1
            attempt = attempt_counts[current_stage.id]

            if current_stage.kind == StageKind.AGENT:
                outcome, feedback, paused_task = self._run_agent_stage(
                    task=task,
                    stage=current_stage,
                    attempt=attempt,
                    worktree_path=worktree_path,
                    config=config,
                    feedback=feedback,
                )
                if paused_task is not None:
                    return paused_task
            elif current_stage.kind == StageKind.COMMAND:
                outcome, feedback = self._run_command_stage(
                    task=task,
                    stage=current_stage,
                    attempt=attempt,
                    worktree_path=worktree_path,
                    config=config,
                )
            elif current_stage.kind == StageKind.GATE:
                gate_result = self._run_gate_stage(
                    task=task,
                    stage=current_stage,
                    attempt=attempt,
                    worktree_path=worktree_path,
                    config=config,
                    base_ref=base_ref,
                    auto_commit=auto_commit,
                )
                if gate_result is not None:
                    return gate_result
                outcome = StageOutcome.SUCCESS
                feedback = None
            else:
                raise InvalidPipelineConfigError(f"Unsupported stage kind: {current_stage.kind}")

            if outcome in {StageOutcome.FAILURE, StageOutcome.ESCALATE}:
                failure_counts[current_stage.id] += 1
                next_stage = resolve_next_stage(stages, current_stage.id, outcome)
                exceeded = failure_counts[current_stage.id] > current_stage.max_retries
                if next_stage is None or exceeded:
                    return self._store.transition_task(
                        task.task_id,
                        TaskStatus.FAILED,
                        current_stage=current_stage.id,
                        error=feedback or f"Stage '{current_stage.id}' failed.",
                    )
                current_stage = next_stage
                continue

            next_stage = resolve_next_stage(stages, current_stage.id, StageOutcome.SUCCESS)
            if next_stage is None:
                return self._finalize_completed(
                    task.task_id,
                    task.title,
                    worktree_path,
                    auto_commit,
                    final_stage=current_stage.id,
                )
            current_stage = next_stage

    def _record_agent_step(
        self,
        *,
        task_id: str,
        stage: PipelineStageConfig,
        runner_name: str,
        model: str,
        attempt: int,
        result: RunResult,
        status: str,
        summary: str | None = None,
        error: str | None = None,
    ) -> None:
        self._store.record_step_run(
            task_id,
            StepRunInput(
                stage_id=stage.id,
                role=stage.role,
                runner=result.runner or runner_name,
                model=result.model or model,
                attempt=attempt,
                exit_code=result.exit_code,
                status=status,
                duration_sec=result.duration_sec,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cached_tokens=result.cached_tokens,
                cost_usd=result.cost_usd,
                summary=summary,
                error=error,
            ),
        )

    def _run_agent_stage(
        self,
        *,
        task: TaskRecord,
        stage: PipelineStageConfig,
        attempt: int,
        worktree_path: Path,
        config: FactoryConfig,
        feedback: str | None,
    ) -> tuple[StageOutcome, str | None, TaskRecord | None]:
        runner, model = self._runner_registry.resolve_for_role(stage.role or "", config.roles)
        snapshot: WorktreeSnapshot | None = (
            self._worktree_manager.capture_snapshot(worktree_path) if stage.read_only else None
        )
        prompt = build_stage_prompt(stage, task, feedback=feedback)
        result: RunResult = runner.run(
            RunRequest(
                workspace_dir=worktree_path,
                prompt=prompt,
                model=model,
                timeout_sec=config.timeouts.agent_timeout_sec,
                read_only=stage.read_only,
            )
        )

        if snapshot is not None:
            violations = self._worktree_manager.restore_snapshot(worktree_path, snapshot)
            if violations:
                violation_msg = f"Read-only stage violation: {', '.join(violations)}"
                self._record_agent_step(
                    task_id=task.task_id,
                    stage=stage,
                    runner_name=runner.name,
                    model=model,
                    attempt=attempt,
                    result=result,
                    status="failure",
                    summary=f"Reverted illegal changes: {', '.join(violations)}",
                    error=violation_msg,
                )
                return StageOutcome.FAILURE, violation_msg, None

        if result.status == RunStatus.COOLDOWN:
            reason = result.error or "Rate limit / cooldown"
            self._record_agent_step(
                task_id=task.task_id,
                stage=stage,
                runner_name=runner.name,
                model=model,
                attempt=attempt,
                result=result,
                status="cooldown",
                error=reason,
            )
            paused = self._store.pause_for_cooldown(
                task.task_id,
                retry_after=_compute_retry_after_iso(result.retry_after_sec),
                reason=reason,
            )
            return StageOutcome.FAILURE, result.error, paused

        if result.status in {RunStatus.ERROR, RunStatus.TIMEOUT}:
            err_msg = result.error or result.output or f"Agent stage '{stage.id}' failed."
            self._record_agent_step(
                task_id=task.task_id,
                stage=stage,
                runner_name=runner.name,
                model=model,
                attempt=attempt,
                result=result,
                status="failure",
                summary=_summarize_text(result.output),
                error=err_msg,
            )
            return StageOutcome.FAILURE, err_msg, None

        outcome = parse_audit_outcome(result.output) if stage.read_only else StageOutcome.SUCCESS
        step_status = "success" if outcome == StageOutcome.SUCCESS else outcome.value
        self._record_agent_step(
            task_id=task.task_id,
            stage=stage,
            runner_name=runner.name,
            model=model,
            attempt=attempt,
            result=result,
            status=step_status,
            summary=_summarize_text(result.output),
        )
        next_feedback = result.output if outcome != StageOutcome.SUCCESS else None
        return outcome, next_feedback, None

    def _run_command_stage(
        self,
        *,
        task: TaskRecord,
        stage: PipelineStageConfig,
        attempt: int,
        worktree_path: Path,
        config: FactoryConfig,
    ) -> tuple[StageOutcome, str | None]:
        report = self._checker.run_commands(
            workspace_dir=worktree_path,
            commands=stage.commands,
            command_config=config.commands,
            timeout_sec=config.timeouts.command_timeout_sec,
        )
        duration = sum(item.duration_sec for item in report.results)
        exit_code = 0 if report.passed else next(
            (item.exit_code for item in report.results if not item.passed),
            1,
        )
        self._store.record_step_run(
            task.task_id,
            StepRunInput(
                stage_id=stage.id,
                role=stage.role,
                runner="subprocess_checker",
                model=None,
                attempt=attempt,
                exit_code=exit_code,
                status="success" if report.passed else "failure",
                duration_sec=duration,
                summary=f"Executed {len(report.results)} command(s)",
                error=report.failure_summary,
            ),
        )
        if report.passed:
            return StageOutcome.SUCCESS, None
        return StageOutcome.FAILURE, report.failure_summary

    def _run_gate_stage(
        self,
        *,
        task: TaskRecord,
        stage: PipelineStageConfig,
        attempt: int,
        worktree_path: Path,
        config: FactoryConfig,
        base_ref: str,
        auto_commit: bool,
    ) -> TaskRecord | None:
        changed_files, added_lines, deleted_lines = self._worktree_manager.inspect_diff(
            worktree_path, base_ref=base_ref
        )
        evaluation = evaluate_risk(
            changed_files=changed_files,
            added_lines=added_lines,
            deleted_lines=deleted_lines,
            policy=config.risk_policy,
        )
        rules_text = ", ".join(evaluation.triggered_rules) if evaluation.triggered_rules else "none"
        summary = (
            f"{evaluation.level.value}: {len(evaluation.changed_files)} file(s), "
            f"{evaluation.total_diff_lines} line(s), rules={rules_text}"
        )
        self._store.record_step_run(
            task.task_id,
            StepRunInput(
                stage_id=stage.id,
                role=stage.role,
                runner="risk_gate",
                model=None,
                attempt=attempt,
                exit_code=0,
                status="success",
                summary=summary,
            ),
        )
        if evaluation.level == RiskLevel.HIGH_RISK:
            if auto_commit:
                self._worktree_manager.commit_changes(
                    worktree_path, f"factory({task.task_id}): {task.title}"
                )
            return self._store.transition_task(
                task.task_id,
                TaskStatus.AWAITING_APPROVAL,
                current_stage=stage.id,
            )
        return None

    def _finalize_completed(
        self,
        task_id: str,
        title: str,
        worktree_path: Path,
        auto_commit: bool,
        *,
        final_stage: str | None = None,
    ) -> TaskRecord:
        if auto_commit:
            self._worktree_manager.commit_changes(worktree_path, f"factory({task_id}): {title}")
        return self._store.transition_task(
            task_id,
            TaskStatus.COMPLETED,
            current_stage=final_stage,
        )
