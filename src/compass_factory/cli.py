"""Thin CLI client for Compass Factory."""

from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table

from compass_factory import __version__
from compass_factory.adapters.config_loader import CascadeConfigLoader, ConfigLoadError
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.runner_factory import build_default_runner_registry
from compass_factory.adapters.sqlite_store import SqliteTaskStore, TaskNotFoundError
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.fsm import InvalidPipelineConfigError, InvalidStateTransitionError
from compass_factory.core.models import FactoryConfig, StepRunRecord, TaskRecord, TaskStatus
from compass_factory.core.orchestrator import SddPipelineOrchestrator

app = typer.Typer(
    name="factory",
    help="Compass Factory: Orquestador SDD autónomo y auditable.",
    no_args_is_help=True,
)
console = Console(width=140)


def _to_jsonable(value: Any) -> Any:
    """Recursively convert dataclasses, Paths, and Enums to JSON-serializable objects."""
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _to_jsonable(v) for k, v in asdict(value).items()}
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(item) for item in value]
    return value


def _render_config_tables(cfg: FactoryConfig) -> None:
    """Render effective FactoryConfig as Rich tables."""
    cmd_table = Table(title="Effective Configuration")
    cmd_table.add_column("Key", style="cyan")
    cmd_table.add_column("Value")
    cmd_table.add_row("db_path", str(cfg.db_path))
    cmd_table.add_row("worktree_base_dir", str(cfg.worktree_base_dir))
    cmd_table.add_row("brain_path", str(cfg.brain_path) if cfg.brain_path else "N/A")
    cmd_table.add_row("commands.worktree_setup_cmd", cfg.commands.worktree_setup_cmd)
    cmd_table.add_row("commands.test_cmd", cfg.commands.test_cmd)
    cmd_table.add_row("commands.lint_cmd", cfg.commands.lint_cmd)
    cmd_table.add_row("commands.e2e_cmd", cfg.commands.e2e_cmd)
    cmd_table.add_row("risk_policy.auto_merge_low_risk", str(cfg.risk_policy.auto_merge_low_risk))
    cmd_table.add_row("risk_policy.max_diff_lines", str(cfg.risk_policy.max_diff_lines))
    console.print(cmd_table)

    stage_table = Table(title="Pipeline Stages")
    stage_table.add_column("ID", style="green")
    stage_table.add_column("Kind")
    stage_table.add_column("Enabled")
    stage_table.add_column("Role / Commands")
    stage_table.add_column("Routing")
    for stage in cfg.stages:
        target = stage.role or ", ".join(stage.commands) or "-"
        routing = ", ".join(
            part
            for part in (
                f"fail->{stage.on_failure_goto}" if stage.on_failure_goto else "",
                f"escalate->{stage.on_escalate_goto}" if stage.on_escalate_goto else "",
            )
            if part
        )
        stage_table.add_row(
            stage.id,
            stage.kind.value,
            str(stage.enabled),
            target,
            routing or "-",
        )
    console.print(stage_table)


def _render_task_list(tasks: list[TaskRecord]) -> None:
    """Render queued and historical tasks as a Rich table."""
    if not tasks:
        typer.echo("No tasks found.")
        return

    table = Table(title="Factory Tasks")
    table.add_column("Task ID", style="cyan", overflow="fold")
    table.add_column("Status", style="bold")
    table.add_column("Stage")
    table.add_column("Title", overflow="fold")
    table.add_column("Cost (USD)")
    for task in tasks:
        table.add_row(
            task.task_id,
            task.status.value,
            task.current_stage,
            task.title,
            f"{task.total_cost_usd:.4f}",
        )
    console.print(table)


def _render_task_detail(task: TaskRecord, steps: list[StepRunRecord]) -> None:
    """Render detailed task state and recorded step runs."""
    detail = Table(title=f"Task {task.task_id}")
    detail.add_column("Field", style="cyan")
    detail.add_column("Value", overflow="fold")
    detail.add_row("title", task.title)
    detail.add_row("status", task.status.value)
    detail.add_row("current_stage", task.current_stage)
    detail.add_row("repo_path", task.repo_path)
    detail.add_row("paused_from_stage", task.paused_from_stage or "-")
    detail.add_row("retry_after", task.retry_after or "-")
    detail.add_row("branch_name", task.branch_name or "-")
    detail.add_row(
        "tokens (in/out/cached)",
        f"{task.total_input_tokens}/{task.total_output_tokens}/{task.total_cached_tokens}",
    )
    detail.add_row("total_cost_usd", f"{task.total_cost_usd:.4f}")
    if task.error:
        detail.add_row("error", task.error)
    console.print(detail)

    if not steps:
        typer.echo("No step runs recorded.")
        return

    step_table = Table(title="Step Runs")
    step_table.add_column("#")
    step_table.add_column("Stage", style="green")
    step_table.add_column("Role")
    step_table.add_column("Runner/Model")
    step_table.add_column("Status")
    step_table.add_column("Summary", overflow="fold")
    for step in steps:
        runner_model = "/".join(part for part in (step.runner, step.model) if part) or "-"
        step_table.add_row(
            str(step.attempt),
            step.stage_id,
            step.role or "-",
            runner_model,
            step.status,
            step.summary or step.error or "-",
        )
    console.print(step_table)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"compass-factory v{__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-v",
            callback=_version_callback,
            is_eager=True,
            help="Show the compass-factory version and exit.",
        ),
    ] = False,
) -> None:
    """Compass Factory thin CLI entrypoint."""


@app.command("config")
def config_command(
    repo: Annotated[Path, typer.Option("--repo", help="Target repository directory.")],
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit configuration as JSON."),
    ] = False,
) -> None:
    """Resolve and display the effective configuration for a repository."""
    cfg = _load_effective_config(repo=repo, global_config=global_config)
    if json_output:
        typer.echo(json.dumps(_to_jsonable(cfg), indent=2))
        return
    _render_config_tables(cfg)


def _require_task_with_steps(db: Path, task_id: str) -> tuple[TaskRecord, list[StepRunRecord]]:
    """Open SQLite store and return an existing task and its step runs, or exit 1."""
    if not db.is_file():
        typer.echo(
            f"Error: Task '{task_id}' not found (database does not exist: {db}).",
            err=True,
        )
        raise typer.Exit(code=1)
    store = SqliteTaskStore(db)
    store.initialize()
    task = store.get_task(task_id)
    if task is None:
        typer.echo(f"Error: Task '{task_id}' not found.", err=True)
        raise typer.Exit(code=1)
    return task, store.list_step_runs(task_id)


@app.command("status")
def status_command(
    task_id: Annotated[
        str | None,
        typer.Argument(help="Optional task ID to inspect."),
    ] = None,
    db: Annotated[
        Path,
        typer.Option("--db", help="Path to SQLite factory.db."),
    ] = Path("factory.db"),
) -> None:
    """List queued/executed tasks or inspect a single task and its step runs."""
    if task_id is None:
        if not db.is_file():
            typer.echo("No tasks found.")
            return
        store = SqliteTaskStore(db)
        store.initialize()
        _render_task_list(store.list_tasks())
        return

    task, steps = _require_task_with_steps(db, task_id)
    _render_task_detail(task, steps)


def _load_effective_config(
    repo: Path,
    global_config: Path | None,
    db: Path | None = None,
) -> FactoryConfig:
    """Resolve effective FactoryConfig and apply optional --db override."""
    loader = CascadeConfigLoader()
    try:
        cfg = loader.load(repo_path=repo, global_config_path=global_config)
    except (ConfigLoadError, InvalidPipelineConfigError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if db is not None:
        cfg = replace(cfg, db_path=db)
    return cfg


def _build_orchestrator(cfg: FactoryConfig) -> tuple[SqliteTaskStore, SddPipelineOrchestrator]:
    """Wire persistence, worktrees, runners, and deterministic checker into orchestrator."""
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=build_default_runner_registry(),
        checker=SubprocessChecker(),
    )
    return store, orchestrator


def _emit_task_output(
    task: TaskRecord,
    steps: list[StepRunRecord],
    *,
    json_output: bool,
) -> None:
    """Render a task and its step runs in JSON or Rich table format."""
    if json_output:
        payload = {**_to_jsonable(task), "steps": _to_jsonable(steps)}
        typer.echo(json.dumps(payload, indent=2))
    else:
        _render_task_detail(task, steps)
    if task.status == TaskStatus.FAILED:
        raise typer.Exit(code=1)


@app.command("run")
def run_command(
    repo: Annotated[Path, typer.Option("--repo", help="Target repository directory.")],
    task: Annotated[str, typer.Option("--task", help="Task title or goal description.")],
    task_id: Annotated[
        str | None,
        typer.Option("--task-id", help="Optional explicit task ID."),
    ] = None,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    base_ref: Annotated[
        str,
        typer.Option("--base-ref", help="Git ref to branch the task worktree from."),
    ] = "HEAD",
    enqueue_only: Annotated[
        bool,
        typer.Option("--enqueue-only", help="Enqueue task without executing immediately."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit task state and step runs as JSON."),
    ] = False,
) -> None:
    """Enqueue and optionally execute an autonomous SDD task."""
    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    store, orchestrator = _build_orchestrator(cfg)

    queued = orchestrator.enqueue_task(
        repo_path=repo,
        title=task,
        config=cfg,
        task_id=task_id,
    )
    if enqueue_only:
        _emit_task_output(queued, [], json_output=json_output)
        return

    final_task = orchestrator.run_task(
        queued.task_id,
        repo_path=repo,
        config=cfg,
        base_ref=base_ref,
    )
    _emit_task_output(final_task, store.list_step_runs(final_task.task_id), json_output=json_output)


@app.command("resume")
def resume_command(
    task_id: Annotated[
        str | None,
        typer.Argument(help="Optional task ID to resume directly."),
    ] = None,
    repo: Annotated[Path, typer.Option("--repo", help="Target repository directory.")] = Path("."),
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    now: Annotated[
        str | None,
        typer.Option("--now", help="Optional UTC ISO-8601 timestamp for cooldown evaluation."),
    ] = None,
    base_ref: Annotated[
        str,
        typer.Option("--base-ref", help="Git ref to branch from if worktree must be created."),
    ] = "HEAD",
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit resumed task state and step runs as JSON."),
    ] = False,
) -> None:
    """Resume a paused/queued task by ID or claim the next runnable task from the queue."""
    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    store, orchestrator = _build_orchestrator(cfg)

    try:
        if task_id is not None:
            final_task: TaskRecord | None = orchestrator.run_task(
                task_id,
                repo_path=repo,
                config=cfg,
                base_ref=base_ref,
            )
        else:
            final_task = orchestrator.run_next_from_queue(
                repo_path=repo,
                config=cfg,
                now_iso=now,
                base_ref=base_ref,
            )
    except (LookupError, TaskNotFoundError, InvalidStateTransitionError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if final_task is None:
        if json_output:
            typer.echo(json.dumps({"task_id": None, "status": None, "steps": []}, indent=2))
        else:
            typer.echo("No runnable tasks in queue.")
        return

    _emit_task_output(final_task, store.list_step_runs(final_task.task_id), json_output=json_output)


@app.command("logs")
def logs_command(
    task_id: Annotated[str, typer.Argument(help="Task ID whose execution logs to inspect.")],
    db: Annotated[
        Path,
        typer.Option("--db", help="Path to SQLite factory.db."),
    ] = Path("factory.db"),
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit task state and step runs as JSON."),
    ] = False,
) -> None:
    """Display recorded stage runs, errors, and token/cost totals for a task."""
    task, steps = _require_task_with_steps(db, task_id)
    if json_output:
        payload = {**_to_jsonable(task), "steps": _to_jsonable(steps)}
        typer.echo(json.dumps(payload, indent=2))
        return
    _render_task_detail(task, steps)
