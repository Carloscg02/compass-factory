"""Thin CLI client for Compass Factory."""

from __future__ import annotations

import json
import os
import re
import signal
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text

from compass_factory import __version__
from compass_factory.adapters.check_preview import preview_checks
from compass_factory.adapters.config_loader import CascadeConfigLoader, ConfigLoadError
from compass_factory.adapters.docker_checker import DockerChecker
from compass_factory.adapters.factory_bench_runner import BenchError, run_bench
from compass_factory.adapters.gh_issue_tracker import GhIssueTracker
from compass_factory.adapters.gh_pr_delivery import GhPrDelivery, PrDeliveryError
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.notifiers import (
    CompositeNotifier,
    JsonlFileNotifier,
    NullNotifier,
    TelegramNotifier,
)
from compass_factory.adapters.operational_probe import SubprocessOperationalProbe
from compass_factory.adapters.runner_factory import build_default_runner_registry
from compass_factory.adapters.sqlite_store import (
    BacklogItemNotFoundError,
    SqliteTaskStore,
    TaskNotFoundError,
)
from compass_factory.adapters.telegram_client import UrllibTelegramClient
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.acceptance import evaluate, select_scenarios
from compass_factory.core.acceptance_report import summarize_acceptance
from compass_factory.core.backlog import BacklogService
from compass_factory.core.call_budget import balance
from compass_factory.core.contract import load_contract, within_agreement
from compass_factory.core.decision_gate import (
    deserialize_human_decision,
    format_decision_for_notification,
)
from compass_factory.core.delivery_report import observation, summarize_delivery
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.factory_bench import EXIT_CODES
from compass_factory.core.fsm import (
    DependencyNotMetError,
    InvalidDependencyError,
    InvalidPipelineConfigError,
    InvalidStateTransitionError,
)
from compass_factory.core.hygiene import WorktreeHygieneService
from compass_factory.core.issue_triggers import IssueTriggerService
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    BacklogPriority,
    FactoryConfig,
    IssueSyncReport,
    MergeAuthorizationError,
    PruneReport,
    RoleRoutingConfig,
    StageCheckReport,
    StepRunRecord,
    TaskRecord,
    TaskStatus,
    TelegramPollSummary,
    WorkerRunSummary,
    WorkflowMetricsSummary,
    WorkflowProfile,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.retry import RetryIntegrityError
from compass_factory.core.telegram_bot import TelegramBotService
from compass_factory.core.verification import (
    deserialize_verification_evidence,
    format_evidence_compact_summary,
    verification_evidence_to_dict,
)
from compass_factory.core.worker import FactoryWorker
from compass_factory.core.workflows import (
    RUNTIME_KEY_ACTIVE_PRESET,
    RUNTIME_KEY_ROLE_OVERRIDES,
    RUNTIME_SCOPE_GLOBAL,
    describe_effective_roles,
    deserialize_role_overrides,
    is_decision_gate_stage,
    parse_role_override_spec,
    serialize_role_overrides,
)
from compass_factory.ports.artifact_store import ArtifactStoreError
from compass_factory.ports.issue_tracker import IssueTrackerError
from compass_factory.ports.live_log import LiveLogSinkPort
from compass_factory.ports.notifier import NotifierPort
from compass_factory.ports.pr_delivery import PrDeliveryPort
from compass_factory.ports.workflow_loader import WorkflowLoadError
from compass_factory.ports.worktree_manager import WorktreeError

app = typer.Typer(
    name="factory",
    help="Compass Factory: Orquestador SDD autónomo y auditable.",
    no_args_is_help=True,
)
issues_app = typer.Typer(
    name="issues",
    help="Sync and trigger tasks from GitHub Issues.",
    no_args_is_help=True,
)
app.add_typer(issues_app, name="issues")
backlog_app = typer.Typer(
    name="backlog",
    help="Manage integrated backlog phases, feature specs, and docs/brain/backlog.md.",
    no_args_is_help=True,
)
app.add_typer(backlog_app, name="backlog")
console = Console(width=140, markup=False)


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


def _task_to_jsonable(task: TaskRecord) -> dict[str, Any]:
    """Convert TaskRecord to JSON-ready dict including structured verification_evidence."""
    payload = dict(_to_jsonable(task))
    evidence = deserialize_verification_evidence(task.verification_evidence_json)
    payload["verification_evidence"] = (
        verification_evidence_to_dict(evidence) if evidence is not None else None
    )
    return payload


def _render_config_tables(cfg: FactoryConfig) -> None:
    """Render effective FactoryConfig as Rich tables."""
    cmd_table = Table(title="Effective Configuration")
    cmd_table.add_column("Key", style="cyan")
    cmd_table.add_column("Value")
    cmd_table.add_row("workflow", cfg.workflow)
    cmd_table.add_row("workflows_dir", str(cfg.workflows_dir) if cfg.workflows_dir else "N/A")
    cmd_table.add_row("active_preset", cfg.active_preset or "none")
    cmd_table.add_row(
        "presets",
        ", ".join(sorted(cfg.presets)) if cfg.presets else "none",
    )
    cmd_table.add_row("db_path", str(cfg.db_path))
    cmd_table.add_row("worktree_base_dir", str(cfg.worktree_base_dir))
    cmd_table.add_row("brain_path", str(cfg.brain_path) if cfg.brain_path else "N/A")
    cmd_table.add_row("commands.worktree_setup_cmd", cfg.commands.worktree_setup_cmd)
    cmd_table.add_row("commands.test_cmd", cfg.commands.test_cmd)
    cmd_table.add_row("commands.lint_cmd", cfg.commands.lint_cmd)
    cmd_table.add_row("commands.e2e_cmd", cfg.commands.e2e_cmd)
    cmd_table.add_row(
        "commands.extra_checks",
        "; ".join(cfg.commands.extra_checks) if cfg.commands.extra_checks else "N/A",
    )
    cmd_table.add_row("risk_policy.auto_merge_low_risk", str(cfg.risk_policy.auto_merge_low_risk))
    cmd_table.add_row("risk_policy.max_diff_lines", str(cfg.risk_policy.max_diff_lines))
    cmd_table.add_row(
        "budget.max_task_tokens",
        str(cfg.budget.max_task_tokens) if cfg.budget.max_task_tokens > 0 else "unlimited",
    )
    cmd_table.add_row("budget.max_cooldown_retries", str(cfg.budget.max_cooldown_retries))
    cmd_table.add_row("docker.enabled", str(cfg.docker.enabled))
    cmd_table.add_row("docker.image", cfg.docker.image)
    cmd_table.add_row("docker.network", cfg.docker.network)
    cmd_table.add_row("docker.memory_limit", cfg.docker.memory_limit)
    cmd_table.add_row("docker.cpus", str(cfg.docker.cpus))
    cmd_table.add_row("docker.pids_limit", str(cfg.docker.pids_limit))
    cmd_table.add_row("verify_docker.enabled", str(cfg.verify_docker.enabled))
    cmd_table.add_row("verify_docker.image", cfg.verify_docker.image or "N/A")
    cmd_table.add_row("verify_docker.binary", cfg.verify_docker.binary)
    cmd_table.add_row("verify_docker.network", cfg.verify_docker.network)
    cmd_table.add_row("verify_docker.memory_limit", cfg.verify_docker.memory_limit)
    cmd_table.add_row("verify_docker.cpus", str(cfg.verify_docker.cpus))
    cmd_table.add_row("verify_docker.pids_limit", str(cfg.verify_docker.pids_limit))
    cmd_table.add_row("verify_docker.shm_size", cfg.verify_docker.shm_size or "none")
    cmd_table.add_row("git_sync.fetch_before_worktree", str(cfg.git_sync.fetch_before_worktree))
    cmd_table.add_row("git_sync.remote", cfg.git_sync.remote)
    cmd_table.add_row("git_sync.default_branch", cfg.git_sync.default_branch or "auto")
    cmd_table.add_row("git_sync.merge_before_push", str(cfg.git_sync.merge_before_push))
    cmd_table.add_row(
        "git_sync.max_conflict_resolve_attempts",
        str(cfg.git_sync.max_conflict_resolve_attempts),
    )
    cmd_table.add_row("git_sync.conflict_resolver_role", cfg.git_sync.conflict_resolver_role)
    cmd_table.add_row(
        "git_sync.auto_prune_after_complete",
        str(cfg.git_sync.auto_prune_after_complete),
    )
    cmd_table.add_row("git_sync.prune_retention_days", str(cfg.git_sync.prune_retention_days))
    cmd_table.add_row("issues.enabled", str(cfg.issues.enabled))
    cmd_table.add_row("issues.trigger_label", cfg.issues.trigger_label)
    cmd_table.add_row("issues.queued_label", cfg.issues.queued_label)
    cmd_table.add_row("issues.remove_trigger_label", str(cfg.issues.remove_trigger_label))
    cmd_table.add_row("issues.comment_on_enqueue", str(cfg.issues.comment_on_enqueue))
    cmd_table.add_row("issues.limit", str(cfg.issues.limit))
    cmd_table.add_row("issues.pause_after_spec", str(cfg.issues.pause_after_spec))
    cmd_table.add_row("issues.workflow", cfg.issues.workflow or "default")
    cmd_table.add_row("artifacts.root_dir", str(cfg.artifacts.root_dir))
    cmd_table.add_row("artifacts.retention_days", str(cfg.artifacts.retention_days))
    cmd_table.add_row(
        "artifacts.auto_prune_on_complete",
        str(cfg.artifacts.auto_prune_on_complete),
    )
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

    roles_table = Table(title="Role Routing")
    roles_table.add_column("Role", style="cyan")
    roles_table.add_column("Runner")
    roles_table.add_column("Model")
    for role_name, routing in sorted(cfg.roles.items()):
        roles_table.add_row(role_name, routing.runner, routing.model)
    console.print(roles_table)


def _render_task_list(tasks: list[TaskRecord]) -> None:
    """Render queued and historical tasks as a Rich table."""
    if not tasks:
        typer.echo("No tasks found.")
        return

    table = Table(title="Factory Tasks")
    table.add_column("Task ID", style="cyan", overflow="fold")
    table.add_column("Workflow")
    table.add_column("Status", style="bold")
    table.add_column("Stage")
    table.add_column("Title", overflow="fold")
    table.add_column("Cost (USD)")
    for task in tasks:
        table.add_row(
            task.task_id,
            task.workflow_name,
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
    detail.add_row("workflow_name", task.workflow_name)
    if task.model_preset:
        detail.add_row("model_preset", task.model_preset)
    if task.role_overrides_json:
        detail.add_row("role_overrides", task.role_overrides_json)
    detail.add_row("status", task.status.value)
    detail.add_row("current_stage", task.current_stage)
    detail.add_row("repo_path", task.repo_path)
    detail.add_row("paused_from_stage", task.paused_from_stage or "-")
    detail.add_row("retry_after", task.retry_after or "-")
    detail.add_row("branch_name", task.branch_name or "-")
    if task.depends_on_task_id:
        detail.add_row("depends_on_task_id", task.depends_on_task_id)
    if task.source_issue_number is not None:
        detail.add_row("source_issue_number", f"#{task.source_issue_number}")
    if task.source_issue_url:
        detail.add_row("source_issue_url", task.source_issue_url)
    if task.pr_url:
        detail.add_row("pr_url", task.pr_url)
    if task.pause_after_spec:
        detail.add_row("pause_after_spec", "True")
    if task.enable_refuter:
        detail.add_row("enable_refuter", "True")
    if task.context_brief:
        brief = task.context_brief.strip()
        rendered_brief = f"{brief[:400]}..." if len(brief) > 400 else brief
        detail.add_row("context_brief", rendered_brief)
    if task.pending_decision_json:
        try:
            rendered_decision = format_decision_for_notification(
                deserialize_human_decision(task.pending_decision_json)
            )
        except ValueError:
            rendered_decision = task.pending_decision_json
        detail.add_row("pending_decision", rendered_decision)
    detail.add_row(
        "tokens (in/out/cached)",
        f"{task.total_input_tokens}/{task.total_output_tokens}/{task.total_cached_tokens}",
    )
    detail.add_row("total_cost_usd", f"{task.total_cost_usd:.4f}")
    evidence = deserialize_verification_evidence(task.verification_evidence_json)
    if evidence is not None:
        detail.add_row("verification_evidence", format_evidence_compact_summary(evidence))
    if task.error:
        detail.add_row("error", task.error)
    console.print(detail)

    if evidence is not None and evidence.checks:
        checks_table = Table(title="Verification Checks")
        checks_table.add_column("Command", style="cyan", overflow="fold")
        checks_table.add_column("Status")
        checks_table.add_column("Exit Code")
        checks_table.add_column("Duration")
        for check in evidence.checks:
            checks_table.add_row(
                check.command,
                "PASS" if check.passed else "FAIL",
                str(check.exit_code),
                f"{check.duration_sec:.2f}s",
            )
        console.print(checks_table)

    if evidence is not None and evidence.artifacts:
        art_table = Table(title="Verification Artifacts")
        art_table.add_column("Path", style="cyan", overflow="fold")
        art_table.add_column("Kind")
        art_table.add_column("MIME Type")
        art_table.add_column("Size (B)")
        for art in evidence.artifacts:
            art_table.add_row(
                art.path,
                art.kind,
                art.mime_type or "-",
                str(art.size_bytes) if art.size_bytes is not None else "-",
            )
        console.print(art_table)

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


@app.command("evals")
def evals_command(
    repo: Annotated[Path, typer.Option("--repo", help="Trusted checkout defining factory.yaml.")],
    candidate: Annotated[
        Path | None, typer.Option("--candidate", help="Directory under test, defaults to --repo.")
    ] = None,
    global_config: Annotated[Path | None, typer.Option("--global-config")] = None,
    title: Annotated[
        str | None, typer.Option("--title", help="Select scenarios as for this task title.")
    ] = None,
    repeat: Annotated[int, typer.Option("--repeat", min=1, max=20)] = 1,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Run acceptance scenarios without models, queue writes or PR delivery."""
    try:
        cfg = CascadeConfigLoader().load(repo_path=repo, global_config_path=global_config)
    except (ConfigLoadError, InvalidPipelineConfigError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from exc
    workspace = (candidate or repo).resolve()
    if cfg.acceptance.mode == "off" or not workspace.is_dir():
        typer.echo("Enable acceptance and provide an existing candidate directory.", err=True)
        raise typer.Exit(2)
    checker = DockerChecker(default_config=cfg.verify_docker)

    def run(command: str) -> StageCheckReport:
        return checker.run_commands(
            workspace, (command,), cfg.commands, cfg.timeouts.command_timeout_sec
        )

    try:
        # Without a task filter calibration covers every configured scenario.
        policy = select_scenarios(cfg.acceptance, title) if title is not None else cfg.acceptance
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    receipts = [evaluate(policy, run) for _ in range(repeat)]
    if json_output:
        payload = receipts[0] if repeat == 1 else receipts
        typer.echo(json.dumps(_to_jsonable(payload), indent=2))
    else:
        for index, receipt in enumerate(receipts, start=1):
            typer.echo(f"{index}/{repeat} · {receipt.mode} · {receipt.fingerprint}")
            for result in receipt.results:
                typer.echo(
                    f"{result.status.upper()} {result.id} ({result.duration_sec:.2f}s) "
                    f"{result.criterion} {result.reason or ''}".rstrip()
                )
    if any(receipt.status == "error" for receipt in receipts):
        raise typer.Exit(2)
    if any(receipt.status != "pass" for receipt in receipts):
        raise typer.Exit(1)


_BENCH_LABELS = {
    "pass": "CORRECTO",
    "pending": "PENDIENTE",
    "fail": "FALLO",
    "inconclusive": "INCONCLUSO",
}


@app.command("bench")
def bench_command(
    repo: Annotated[
        Path, typer.Option("--repo", help="Trusted checkout that holds the frozen cases.")
    ] = Path("."),
    candidate: Annotated[
        Path | None, typer.Option("--candidate", help="Checkout under test, defaults to --repo.")
    ] = None,
    baseline: Annotated[
        str | None,
        typer.Option("--baseline", help="Revision or directory. Defaults to each case's own base."),
    ] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Judge two versions of the factory rules with frozen real cases. No models or network."""
    try:
        report = run_bench(repo, candidate, baseline)
    except BenchError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if json_output:
        typer.echo(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        _render_bench(report)
    raise typer.Exit(EXIT_CODES[report["status"]])


def _render_bench(report: dict) -> None:
    typer.echo(f"{_BENCH_LABELS[report['status']]} · {report['digest'][:12]}")
    for case in report["cases"]:
        found = case["detected"]
        typer.echo(
            f"\n{_BENCH_LABELS[case['status']]} {case['id']} · {case['title']}\n"
            f"  detecta {found['candidate']}/{case['defects']} (base {found['baseline']})"
            f" · regresiones {case['regressions']} · bloqueos erróneos {case['wrong_blocks']}"
            f" · inconclusos {case['inconclusive']}"
            f"{' · base inconclusa' if case['baseline_inconclusive'] else ''}"
            f"{' · reglas ausentes ' + str(case['absent']) if case['absent'] else ''}"
            f" · {report['duration_sec'][case['id']]:.2f}s"
        )
        if not case["control_detected"]:
            typer.echo("  El fallo de control no se detectó. Este caso no demuestra nada.")
        for check in case["checks"]:
            result = check["candidate"]
            if result["outcome"] == "correct":
                continue
            seen = result.get("observed") or result.get("error") or "regla ausente"
            seen += f" ({result['detail']})" if result.get("detail") else ""
            wait = f" · pendiente de {check['pending']}" if check["pending"] else ""
            typer.echo(f"  - {check['id']}: se esperaba {check['expected']}; {seen}{wait}")
    history = report["history"]
    typer.echo(f"\nHistorial · {history['changes']} cambios, sin clasificación de referencia")
    for label, side in (("base", history["baseline"]), ("candidata", history["candidate"])):
        if side is None:
            typer.echo(f"  {label}: no disponible en este clon")
            continue
        counts = {**side["decisions"], **{f"por {k}": v for k, v in side["reasons"].items()}}
        text = " · ".join(f"{name} {value}" for name, value in counts.items())
        typer.echo(f"  {label}: {text} · inconclusos {side['inconclusive']}")
    if history["changed"] is not None:
        typer.echo(f"  decisiones distintas: {len(history['changed'])}")
    for text in history["absent"]:
        typer.echo(f"  Ausente: {text}")
    if report["frozen_baselines"]:
        typer.echo("Este clon no tiene alguna versión base. Se usó su resultado congelado.")


def _usage_breakdown(group: dict) -> str:
    entries = []
    for name, usage in group["usage_by_intervention"].items():
        totals = usage["totals"]
        shared = name == "shared" and group.get("discovery", {}).get("sessions")
        if not (usage["tasks"] or shared):
            continue
        cost = totals["known_cost_usd"]
        flags = []
        if not usage["cost_complete"]:
            flags.append("incompleto")
        if name == "undelivered":
            flags.append("pendiente")
        suffix = f" ({', '.join(flags)})" if flags else ""
        entries.append(
            f"{name} · tareas {usage['tasks']} · llamadas {totals['calls']}"
            f" · USD {cost if cost is not None else 'n/a'}{suffix}"
        )
    return "\n    ".join(entries)


@app.command("evals-report")
def evals_report_command(
    db: Annotated[Path, typer.Option("--db", exists=True, dir_okay=False)] = Path("factory.db"),
    repo: Annotated[Path | None, typer.Option("--repo", help="Filter by checkout path.")] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Summarize pipeline observations by suite without rerunning evaluations."""
    store, path = SqliteTaskStore(db), str(repo.resolve()) if repo else None
    records = store.delivery_records(path)
    runs = (run for _, steps, _, _ in records for run in steps if run.runner == "acceptance")
    report = summarize_acceptance(sorted(runs, key=lambda run: run.id))
    delivery = summarize_delivery(records, store.split_orders(path))
    report["delivery"] = delivery
    if json_output:
        typer.echo(json.dumps(report, indent=2))
        return
    if not report["suites"]:
        typer.echo("No recorded acceptance attempts.")
    for suite in report["suites"]:
        typer.echo(
            "{mode} · {fingerprint}\n"
            "First pass {first_pass_tasks}/{tasks} tasks · repaired {repaired_tasks} · "
            "delivery regressions {delivery_regression_tasks}\n"
            "{attempts} attempts · {tool_error_attempts} tool errors · {duration_sec:.2f}s".format(
                **suite
            )
        )
        for item in suite["scenarios"]:
            typer.echo("  {id} · pass {pass} · fail {fail} · error {error}".format(**item))
    if report["invalid_rows"]:
        typer.echo(f"Ignored malformed observations: {report['invalid_rows']}", err=True)
    for task in delivery["tasks"]:
        usage = task["usage"]
        typer.echo(
            f"{task['task_id']} · {task['execution']} · {task['delivery'] or 'unconfirmed'}"
            f" · {task['intervention']} · {usage['calls']} agent calls"
            f" · in {usage['input_tokens']} · cache {usage['cached_tokens']}"
            f" · out {usage['output_tokens']} · {usage['duration_sec']:.1f}s"
            f" · {usage['cost_kind']} · quota {usage['quota']}"
        )
    for order in delivery["orders"]:
        cost = order["totals"]["known_cost_usd"]
        unknown = order["risk_unknown"]
        risk = {"high_risk": "alto", "low_risk": "bajo"}.get(order["risk"], "sin evaluar")
        typer.echo(
            f"Encargo {order['origin']} · tareas {len(order['parts'])} · útiles {order['useful']}"
            f"{f' · sin lanzar {order['pending']}' if order['pending'] else ''}"
            f" · llamadas {order['totals']['calls']} · riesgo {risk}"
            f"{f' ({unknown} sin evaluar)' if unknown and order['risk'] else ''}"
            f" · USD {cost if cost is not None else 'n/a'}"
            f"{'' if order['cost_complete'] else ' (incompleto)'}"
        )
        breakdown = _usage_breakdown(order)
        if breakdown:
            typer.echo(f"  uso por intervención: {breakdown}")
    for cohort in delivery["cohorts"]:
        ratio = cohort["per_delivery"]
        price = ratio["cost_usd"] if ratio else None
        typer.echo(
            f"{cohort['repo']} · {cohort['workflow']} · {cohort['version'] or '?'}"
            f" · {cohort['preset'] or '?'} · {cohort['useful']}/{cohort['tasks']} useful"
            f" · {cohort['autonomous']} autonomous"
            f" · {cohort['interventions']['assisted']} assisted"
            f" · {cohort['interventions']['rescued']} rescued"
            f" · {cohort['interventions']['unknown']} unknown"
            f" · USD per delivery {price if price is not None else 'n/a'}"
        )
        breakdown = _usage_breakdown(cohort)
        if breakdown:
            typer.echo(f"  uso por intervención: {breakdown}")


@app.command("evals-observe")
def evals_observe_command(
    task_id: str,
    kind: str,
    source: Annotated[str, typer.Option("--source")],
    at: Annotated[str, typer.Option("--at", help="ISO timestamp including UTC offset.")],
    db: Annotated[Path, typer.Option("--db", exists=True, dir_okay=False)] = Path("factory.db"),
    revision: Annotated[str | None, typer.Option("--revision")] = None,
    value: Annotated[str | None, typer.Option("--value")] = None,
) -> None:
    """Record pr_opened, merge_requested, merged, deployed, assisted, rescued,
    approval, billing or version evidence without changing execution state.
    """
    try:
        event = observation(kind, source, at, revision, value)
        store = SqliteTaskStore(db)
        store.initialize()
        created = store.record_delivery_event(task_id, **event)
    except (ValueError, TaskNotFoundError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo("Recorded" if created else "Already recorded")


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
    checks: Annotated[
        bool, typer.Option("--checks", help="Preview command stages without executing them.")
    ] = False,
) -> None:
    """Resolve and display the effective configuration for a repository."""
    if checks:
        try:
            if global_config is not None and not global_config.is_file():
                raise ConfigLoadError("Missing global config")
            cfg = CascadeConfigLoader().load(repo_path=repo, global_config_path=global_config)
            plan = preview_checks(repo, cfg)
        except (ConfigLoadError, ValueError, OSError, TypeError) as exc:
            # YAML diagnostics can contain whole lines including credentials.
            typer.echo("Error de configuración. No se pudo obtener el plan.", err=True)
            raise typer.Exit(code=1) from exc
        if json_output:
            typer.echo(json.dumps(plan, indent=2))
        else:
            typer.echo("Plan estático. Ninguna comprobación ejecutada.")
            for stage in plan["stages"]:
                typer.echo(f"{stage['stage']}: {', '.join(stage['checks']) or '—'}")
            typer.echo("Sin configurar o N/A: " + (", ".join(plan["inactive"]) or "—"))
            if plan["undeclared"]:
                typer.echo(
                    "Ausente o no reconocida en architecture.md: " + ", ".join(plan["undeclared"])
                )
            if plan["replaced"]:
                typer.echo("Aviso · Difiere de architecture.md: " + ", ".join(plan["replaced"]))
            if plan["unused"]:
                typer.echo("Aviso · Fuera del plan (total o parcial): " + ", ".join(plan["unused"]))
        return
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


# The agents of the chat that cost money, in one month.
_CHAT_ACCOUNT = re.compile(r"chat-\d{4}-(0[1-9]|1[0-2])")


def _budget_owner(db: Path, owner: str) -> tuple[SqliteTaskStore, Path]:
    store = SqliteTaskStore(db)
    store.initialize()
    if _CHAT_ACCOUNT.fullmatch(owner):
        return store, Path.cwd()
    item = store.get_task(owner) or store.get_discovery_session(owner)
    if item is None:
        try:
            item = store.get_backlog_item(owner)
        except BacklogItemNotFoundError as exc:
            raise typer.BadParameter("Unknown task, Discovery session or backlog item.") from exc
    return store, Path(item.repo_path)


@app.command("audit-report")
def audit_report_command(
    task_id: str,
    db: Annotated[Path, typer.Option("--db", exists=True, dir_okay=False)] = Path("factory.db"),
    step: Annotated[int | None, typer.Option("--step", min=1)] = None,
) -> None:
    """Read full local reviews as JSON. Historical summaries are marked incomplete."""
    _, runs = _require_task_with_steps(db, task_id)
    reports = {r["step_id"]: r for r in SqliteTaskStore(db).list_audit_reports(task_id)}
    for run in runs:
        if (run.role or "").lower() in {"auditor", "reviewer"} and run.id not in reports:
            reports[run.id] = dict(
                step_id=run.id, stage_id=run.stage_id, attempt=run.attempt,
                created_at=run.created_at, legacy=True, incomplete=True,
                raw=None, summary=run.summary, error=run.error,
            )
    if step is not None and step not in reports:
        raise typer.BadParameter("No audit report for that task and step.")
    selected = [reports[k] for k in sorted(reports) if step is None or k == step]
    typer.echo(json.dumps(selected, ensure_ascii=False, indent=2))


@app.command("budget")
def budget_command(
    owner: str,
    db: Annotated[Path, typer.Option("--db", exists=True, dir_okay=False)] = Path("factory.db"),
    global_config: Annotated[Path | None, typer.Option("--global-config", exists=True)] = None,
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Inspect call limits for a task or Discovery with the worker's global configuration."""
    store, repo = _budget_owner(db, owner)
    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    limits = cfg.budget
    if _CHAT_ACCOUNT.fullmatch(owner):
        limits = replace(limits, max_order_calls=limits.chat_calls, experiment=False)
    elif task := store.get_task(owner):
        limits = within_agreement(cfg, load_contract(task.contract_json)).budget
    state = balance(store, owner, limits)
    if json_output:
        typer.echo(json.dumps(state))
        return
    typer.echo(
        "Llamadas · usadas {used} de {limit} · faltan {remaining}"
        " · uso incierto {uncertain}".format(**state)
    )
    typer.echo("El proveedor no garantiza un máximo de tokens por llamada.")
    if state["reason"]:
        typer.echo(state["reason"])
    typer.echo(state["resume"])


@app.command("budget-grant")
def budget_grant_command(
    owner: str,
    extra: Annotated[int, typer.Option("--extra", min=1, max=2**31 - 1)],
    decision: Annotated[str, typer.Option("--decision", help="Unique operator decision ID.")],
    db: Annotated[Path, typer.Option("--db", exists=True, dir_okay=False)] = Path("factory.db"),
) -> None:
    """Record an explicit task extension. Never runs a task."""
    store, _ = _budget_owner(db, owner)
    try:
        granted = store.grant_calls(owner, extra, decision)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo("Ampliación registrada." if granted else "Decisión ya registrada.")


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
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit task status and verification evidence as JSON."),
    ] = False,
) -> None:
    """List queued/executed tasks or inspect a single task and its step runs."""
    if task_id is None:
        if not db.is_file():
            if json_output:
                typer.echo("[]")
            else:
                typer.echo("No tasks found.")
            return
        store = SqliteTaskStore(db)
        store.initialize()
        tasks = store.list_tasks()
        if json_output:
            typer.echo(json.dumps([_task_to_jsonable(t) for t in tasks], indent=2))
            return
        _render_task_list(tasks)
        return

    task, steps = _require_task_with_steps(db, task_id)
    if json_output:
        payload = {**_task_to_jsonable(task), "steps": _to_jsonable(steps)}
        typer.echo(json.dumps(payload, indent=2))
        return
    _render_task_detail(task, steps)


def _apply_db_override(cfg: FactoryConfig, db: Path | None) -> FactoryConfig:
    """Apply --db override while keeping default artifacts/web paths colocated with db_path."""
    if db is None:
        return cfg
    old_parent = cfg.db_path.parent
    new_parent = db.parent
    default_art_root = (old_parent / "artifacts").resolve()
    updated_artifacts = cfg.artifacts
    if cfg.artifacts.root_dir is None or cfg.artifacts.root_dir == default_art_root:
        updated_artifacts = replace(
            cfg.artifacts,
            root_dir=(new_parent / "artifacts").resolve(),
        )

    updated_web = cfg.web
    default_events = (old_parent / "events.jsonl").resolve()
    default_live_logs = (old_parent / "live_logs").resolve()
    web_events = (
        (new_parent / "events.jsonl").resolve()
        if cfg.web.events_path is None or cfg.web.events_path == default_events
        else cfg.web.events_path
    )
    web_live_logs = (
        (new_parent / "live_logs").resolve()
        if cfg.web.live_logs_dir is None or cfg.web.live_logs_dir == default_live_logs
        else cfg.web.live_logs_dir
    )
    updated_web = replace(
        cfg.web,
        events_path=web_events,
        live_logs_dir=web_live_logs,
    )
    return replace(cfg, db_path=db, artifacts=updated_artifacts, web=updated_web)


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
    return _apply_db_override(cfg, db)


def _build_artifact_store(cfg: FactoryConfig) -> LocalArtifactStore:
    """Instantiate LocalArtifactStore from resolved FactoryConfig."""
    return LocalArtifactStore(cfg.artifacts)


def _require_telegram_runtime(cfg: FactoryConfig) -> str:
    """Validate fail-closed Telegram allowlist and return bot token from env."""
    if not cfg.telegram.allowed_chat_ids:
        typer.echo(
            "Error: telegram.allowed_chat_ids must not be empty (fail-closed).",
            err=True,
        )
        raise typer.Exit(code=1)
    token = os.environ.get(cfg.telegram.bot_token_env, "").strip()
    if not token:
        typer.echo(
            f"Error: Missing Telegram bot token in env '{cfg.telegram.bot_token_env}'.",
            err=True,
        )
        raise typer.Exit(code=1)
    return token


def _build_notifier(
    events_file: Path | None,
    *,
    telegram_client: UrllibTelegramClient | None = None,
    telegram_chat_ids: tuple[int, ...] = (),
) -> NotifierPort:
    """Build single or composite NotifierPort for CLI commands."""
    notifiers: list[NotifierPort] = []
    if events_file is not None:
        notifiers.append(JsonlFileNotifier(events_file))
    if telegram_client is not None and telegram_chat_ids:
        notifiers.append(TelegramNotifier(telegram_client, telegram_chat_ids))
    if not notifiers:
        return NullNotifier()
    if len(notifiers) == 1:
        return notifiers[0]
    return CompositeNotifier(notifiers)


def _build_orchestrator(
    cfg: FactoryConfig,
    *,
    events_file: Path | None = None,
    notifier: NotifierPort | None = None,
    pr_delivery: PrDeliveryPort | None = None,
    global_config: Path | None = None,
    live_log_sink: LiveLogSinkPort | None = None,
) -> tuple[SqliteTaskStore, SddPipelineOrchestrator]:
    """Wire persistence, worktrees, runners, checker, PR delivery, and notifier."""
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    resolved_live_sink = live_log_sink
    if resolved_live_sink is None and cfg.web.live_logs_dir is not None:
        resolved_live_sink = JsonlLiveLogSink(cfg.web.live_logs_dir)
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=build_default_runner_registry(docker_config=cfg.docker),
        checker=DockerChecker(default_config=cfg.verify_docker),
        notifier=notifier if notifier is not None else _build_notifier(events_file),
        pr_delivery=pr_delivery if pr_delivery is not None else GhPrDelivery(),
        workflow_loader=FileWorkflowLoader(),
        global_workflows_dir=(global_config.parent / "workflows" if global_config else None),
        artifact_store=_build_artifact_store(cfg),
        live_log_sink=resolved_live_sink,
        operational_probe=SubprocessOperationalProbe(),
    )
    return store, orchestrator


@contextmanager
def _stop_signal_flag() -> Iterator[Callable[[], bool]]:
    """Install SIGINT/SIGTERM handlers on main thread and yield stop_requested predicate."""
    stop_flag = False

    def _handle_stop_signal(_signum: int, _frame: Any) -> None:
        nonlocal stop_flag
        stop_flag = True

    in_main_thread = threading.current_thread() is threading.main_thread()
    prev_sigint: Any = None
    prev_sigterm: Any = None
    if in_main_thread:
        prev_sigint = signal.getsignal(signal.SIGINT)
        prev_sigterm = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGINT, _handle_stop_signal)
        signal.signal(signal.SIGTERM, _handle_stop_signal)

    try:
        yield lambda: stop_flag
    finally:
        if in_main_thread:
            signal.signal(signal.SIGINT, prev_sigint)
            signal.signal(signal.SIGTERM, prev_sigterm)


def _with_spec_checkpoint(cfg: FactoryConfig) -> FactoryConfig:
    """Return a copy of FactoryConfig with require_approval=True on decision-gate stages."""
    updated_stages = tuple(
        replace(stage, require_approval=True) if is_decision_gate_stage(stage) else stage
        for stage in cfg.stages
    )
    return replace(cfg, stages=updated_stages)


def _resolve_governance_config(
    task_id: str,
    repo: Path | None,
    global_config: Path | None,
    db: Path | None,
) -> FactoryConfig:
    """Resolve effective FactoryConfig for governance commands, inferring repo from task row."""
    if repo is not None:
        return _load_effective_config(repo=repo, global_config=global_config, db=db)

    effective_db = db or Path("factory.db")
    task, _ = _require_task_with_steps(effective_db, task_id)
    candidate_repo = Path(task.repo_path)
    target_repo = candidate_repo if candidate_repo.is_dir() else Path(".")
    return _load_effective_config(repo=target_repo, global_config=global_config, db=effective_db)


def _render_worker_summary(summary: WorkerRunSummary) -> None:
    """Render WorkerRunSummary as a Rich table."""
    table = Table(title="Worker Run Summary")
    table.add_column("Metric", style="cyan")
    table.add_column("Value")
    table.add_row("recovered_tasks", str(summary.recovered_tasks))
    table.add_row("processed_tasks", str(summary.processed_tasks))
    table.add_row("completed_tasks", str(summary.completed_tasks))
    table.add_row("failed_tasks", str(summary.failed_tasks))
    table.add_row("paused_tasks", str(summary.paused_tasks))
    table.add_row("awaiting_approval_tasks", str(summary.awaiting_approval_tasks))
    table.add_row("idle_cycles", str(summary.idle_cycles))
    table.add_row("issues_enqueued", str(summary.issues_enqueued))
    table.add_row("stopped_by_signal", str(summary.stopped_by_signal))
    table.add_row("last_task_id", summary.last_task_id or "-")
    console.print(table)


def _emit_task_output(
    task: TaskRecord,
    steps: list[StepRunRecord],
    *,
    json_output: bool,
) -> None:
    """Render a task and its step runs in JSON or Rich table format."""
    if json_output:
        payload = {**_task_to_jsonable(task), "steps": _to_jsonable(steps)}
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
    depends_on: Annotated[
        str | None,
        typer.Option(
            "--depends-on",
            help="Optional parent task ID that must complete before this task runs.",
        ),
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
        str | None,
        typer.Option("--base-ref", help="Git ref to branch the task worktree from."),
    ] = None,
    enqueue_only: Annotated[
        bool,
        typer.Option("--enqueue-only", help="Enqueue task without executing immediately."),
    ] = False,
    pause_after_spec: Annotated[
        bool,
        typer.Option(
            "--pause-after-spec",
            help="Pause for human approval after the spec stage completes.",
        ),
    ] = False,
    refuter: Annotated[
        bool,
        typer.Option(
            "--refuter/--no-refuter",
            help="Enable optional read-only adversarial refuter on blocker findings.",
        ),
    ] = False,
    events_file: Annotated[
        Path | None,
        typer.Option("--events-file", help="Optional JSONL file to append lifecycle events."),
    ] = None,
    pr: Annotated[
        bool,
        typer.Option("--pr", help="Push branch and create/update GitHub PR."),
    ] = False,
    workflow: Annotated[
        str | None,
        typer.Option("--workflow", help="Optional workflow profile name (e.g. sdd, odd)."),
    ] = None,
    preset: Annotated[
        str | None,
        typer.Option("--preset", help="Optional model preset name for this task."),
    ] = None,
    model_overrides: Annotated[
        list[str] | None,
        typer.Option(
            "--model",
            help="Repeatable role=runner:model override for this task.",
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit task state and step runs as JSON."),
    ] = False,
) -> None:
    """Enqueue and optionally execute an autonomous pipeline task."""
    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    if pause_after_spec:
        cfg = _with_spec_checkpoint(cfg)
    if pr:
        cfg = replace(cfg, delivery=replace(cfg.delivery, enabled=True))
    store, orchestrator = _build_orchestrator(
        cfg, events_file=events_file, global_config=global_config
    )

    try:
        parsed_overrides: dict[str, RoleRoutingConfig] = {}
        for spec in model_overrides or ():
            role, routing = parse_role_override_spec(spec)
            parsed_overrides[role] = routing

        queued = orchestrator.enqueue_task(
            repo_path=repo,
            title=task,
            config=cfg,
            task_id=task_id,
            pause_after_spec=pause_after_spec,
            depends_on_task_id=depends_on,
            workflow_name=workflow,
            model_preset=preset,
            role_overrides=parsed_overrides or None,
            enable_refuter=refuter,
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
    except (
        LookupError,
        TaskNotFoundError,
        InvalidDependencyError,
        DependencyNotMetError,
        InvalidStateTransitionError,
        WorkflowLoadError,
        ValueError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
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
        str | None,
        typer.Option("--base-ref", help="Git ref to branch from if worktree must be created."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit resumed task state and step runs as JSON."),
    ] = False,
) -> None:
    """Resume a paused/queued task by ID or claim the next runnable task from the queue."""
    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    store, orchestrator = _build_orchestrator(cfg, global_config=global_config)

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
    except (
        LookupError,
        TaskNotFoundError,
        InvalidDependencyError,
        DependencyNotMetError,
        InvalidStateTransitionError,
    ) as exc:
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


@app.command("approve")
def approve_command(
    task_id: Annotated[str, typer.Argument(help="Task ID awaiting human approval.")],
    repo: Annotated[
        Path | None,
        typer.Option("--repo", help="Optional target repository directory."),
    ] = None,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    note: Annotated[
        str | None,
        typer.Option("--note", help="Optional approval note recorded in step_runs."),
    ] = None,
    merge: Annotated[
        bool | None,
        typer.Option(
            "--merge/--no-merge",
            help="Override delivery.merge_on_human_approval for final PR approval.",
        ),
    ] = None,
    revision: Annotated[
        str | None,
        typer.Option(
            "--revision",
            help="Expected candidate HEAD SHA authorized for merge.",
        ),
    ] = None,
    approved_by: Annotated[
        str | None,
        typer.Option(
            "--approved-by",
            help="Verify the effective account (cli:<current-user>).",
        ),
    ] = None,
    events_file: Annotated[
        Path | None,
        typer.Option("--events-file", help="Optional JSONL file to append lifecycle events."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit task state and step runs as JSON."),
    ] = False,
) -> None:
    """Approve an AWAITING_APPROVAL checkpoint or final risk gate."""
    cfg = _resolve_governance_config(task_id, repo, global_config, db)
    store, orchestrator = _build_orchestrator(
        cfg, events_file=events_file, global_config=global_config
    )
    # Resolve the effective OS account independently of CLI flags and environment labels.
    try:
        import pwd

        effective_actor = f"cli:{pwd.getpwuid(os.geteuid()).pw_name}"
    except (ImportError, KeyError, OSError):
        effective_actor = None
    if approved_by is not None and approved_by != effective_actor:
        raise typer.BadParameter("--approved-by must match the effective CLI account")
    try:
        updated = orchestrator.approve_task(
            task_id,
            note=note,
            config=cfg,
            merge=merge,
            approved_by=effective_actor,
            expected_revision=revision,
        )
    except (
        LookupError,
        TaskNotFoundError,
        InvalidStateTransitionError,
        InvalidPipelineConfigError,
        MergeAuthorizationError,
        PrDeliveryError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if updated.status == TaskStatus.COMPLETED and hasattr(store, "list_backlog_items"):
        BacklogService(store=store, orchestrator=orchestrator).sync_task_status(updated.task_id)
    _emit_task_output(updated, store.list_step_runs(updated.task_id), json_output=json_output)


@app.command("decide")
def decide_command(
    task_id: Annotated[str, typer.Argument(help="Task ID awaiting a human decision.")],
    option_num: Annotated[int, typer.Argument(help="1-based decision option number.")],
    repo: Annotated[
        Path | None,
        typer.Option("--repo", help="Optional target repository directory."),
    ] = None,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    events_file: Annotated[
        Path | None,
        typer.Option("--events-file", help="Optional JSONL file to append lifecycle events."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit task state and step runs as JSON."),
    ] = False,
) -> None:
    """Select a numbered pending decision option and requeue the spec stage."""
    cfg = _resolve_governance_config(task_id, repo, global_config, db)
    store, orchestrator = _build_orchestrator(
        cfg, events_file=events_file, global_config=global_config
    )
    try:
        updated = orchestrator.choose_decision_option(task_id, option_num, config=cfg)
    except (
        ValueError,
        LookupError,
        TaskNotFoundError,
        InvalidStateTransitionError,
        InvalidPipelineConfigError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _emit_task_output(updated, store.list_step_runs(updated.task_id), json_output=json_output)


@app.command("feedback")
def feedback_command(
    task_id: Annotated[str, typer.Argument(help="Task ID awaiting human approval.")],
    message: Annotated[
        str,
        typer.Option("--message", help="Human feedback message for re-execution."),
    ],
    stage: Annotated[
        str | None,
        typer.Option("--stage", help="Optional target pipeline stage to re-run."),
    ] = None,
    repo: Annotated[
        Path | None,
        typer.Option("--repo", help="Optional target repository directory."),
    ] = None,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    events_file: Annotated[
        Path | None,
        typer.Option("--events-file", help="Optional JSONL file to append lifecycle events."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit task state and step runs as JSON."),
    ] = False,
) -> None:
    """Return an AWAITING_APPROVAL task to QUEUED with human feedback."""
    cfg = _resolve_governance_config(task_id, repo, global_config, db)
    store, orchestrator = _build_orchestrator(
        cfg, events_file=events_file, global_config=global_config
    )
    try:
        updated = orchestrator.feedback_task(
            task_id,
            message,
            target_stage=stage,
            config=cfg,
        )
    except (
        ValueError,
        LookupError,
        TaskNotFoundError,
        InvalidStateTransitionError,
        InvalidPipelineConfigError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _emit_task_output(updated, store.list_step_runs(updated.task_id), json_output=json_output)


@app.command("cancel")
def cancel_command(
    task_id: Annotated[str, typer.Argument(help="Task ID to cancel.")],
    repo: Annotated[
        Path | None,
        typer.Option("--repo", help="Optional target repository directory."),
    ] = None,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    reason: Annotated[
        str | None,
        typer.Option("--reason", help="Optional cancellation reason."),
    ] = None,
    cleanup_worktree: Annotated[
        bool,
        typer.Option("--cleanup-worktree", help="Remove isolated Git worktree if present."),
    ] = False,
    events_file: Annotated[
        Path | None,
        typer.Option("--events-file", help="Optional JSONL file to append lifecycle events."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit task state and step runs as JSON."),
    ] = False,
) -> None:
    """Cancel a non-terminal task and optionally clean up its worktree."""
    cfg = _resolve_governance_config(task_id, repo, global_config, db)
    store, orchestrator = _build_orchestrator(
        cfg, events_file=events_file, global_config=global_config
    )
    try:
        cancelled = orchestrator.cancel_task(
            task_id,
            reason=reason,
            cleanup_worktree=cleanup_worktree,
            config=cfg,
        )
    except (
        LookupError,
        TaskNotFoundError,
        InvalidDependencyError,
        DependencyNotMetError,
        InvalidStateTransitionError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if hasattr(store, "list_backlog_items"):
        BacklogService(store=store, orchestrator=orchestrator).sync_task_status(cancelled.task_id)
    _emit_task_output(cancelled, store.list_step_runs(cancelled.task_id), json_output=json_output)


@app.command("retry")
def retry_command(
    task_id: Annotated[str, typer.Argument(help="FAILED task ID to recover or inspect.")],
    stage: Annotated[
        str | None,
        typer.Option("--stage", "-s", help="Target stage ID (or 'delivery') to resume from."),
    ] = None,
    model: Annotated[
        list[str] | None,
        typer.Option("--model", help="Per-task role override as role=runner:model (repeatable)."),
    ] = None,
    note: Annotated[
        str | None,
        typer.Option("--note", help="Optional retry note or park reason."),
    ] = None,
    requested_by: Annotated[
        str,
        typer.Option("--requested-by", help="Operator identifier recorded in audit trail."),
    ] = "cli",
    diagnose: Annotated[
        bool,
        typer.Option("--diagnose", help="Inspect recoverable state and options without mutating."),
    ] = False,
    park: Annotated[
        bool,
        typer.Option("--park", help="Postpone/park FAILED worktree without losing changes."),
    ] = False,
    worktree_recovery: Annotated[
        str | None,
        typer.Option(
            "--worktree-recovery",
            help="Explicit recovery when worktree is missing: reattach or recreate.",
        ),
    ] = None,
    pause_id: Annotated[
        int | None,
        typer.Option("--pause", help="Review pause number shown by --diagnose."),
    ] = None,
    max_corrections: Annotated[
        int | None,
        typer.Option("--max-corrections", help="Corrections allowed after a review pause."),
    ] = None,
    repo: Annotated[
        Path | None,
        typer.Option("--repo", help="Optional target repository directory."),
    ] = None,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    events_file: Annotated[
        Path | None,
        typer.Option("--events-file", help="Optional JSONL file to append lifecycle events."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit diagnostics or updated task state as JSON."),
    ] = False,
) -> None:
    """Inspect, park, or retry a FAILED task from the appropriate pipeline stage."""
    cfg = _resolve_governance_config(task_id, repo, global_config, db)
    store, orchestrator = _build_orchestrator(
        cfg, events_file=events_file, global_config=global_config
    )
    try:
        if diagnose:
            diag = orchestrator.diagnose_retry(task_id, config=cfg)
            if json_output:
                typer.echo(json.dumps(_to_jsonable(diag), indent=2, ensure_ascii=False))
                return
            table = Table(title=f"Retry Diagnostics: {diag.task_id}")
            table.add_column("Field", style="cyan")
            table.add_column("Value")
            table.add_row("status", diag.task_status.value)
            table.add_row("failed_stage", diag.failed_stage)
            table.add_row("failure_cause", diag.failure_cause.value)
            table.add_row("failure_reason", diag.failure_reason)
            if diag.pause:
                table.add_row(
                    "review_pause",
                    f"{diag.pause['id']} · {diag.pause['explanation']} "
                    f"({diag.pause['rejections']}/{diag.pause['limit']})",
                )
                table.add_row(
                    "review_options",
                    "\n".join(f"{o['label']}: {o['description']}" for o in diag.pause["options"]),
                )
            table.add_row("recommended_stage", diag.recommended_stage or "-")
            table.add_row("branch", diag.recoverable_changes.branch_name or "-")
            table.add_row("worktree", diag.recoverable_changes.worktree_path or "-")
            table.add_row(
                "untracked_files",
                ", ".join(diag.recoverable_changes.untracked_files) or "-",
            )
            table.add_row("evidence", diag.evidence_summary)
            if diag.order_change:
                table.add_row("order changed", Text(diag.order_change))
            table.add_row(
                "integrity_issues",
                "; ".join(diag.integrity.issues) if diag.integrity.issues else "ok",
            )
            console.print(table)
            return

        if park:
            parked = orchestrator.park_task(task_id, reason=note, requested_by=requested_by)
            steps = store.list_step_runs(parked.task_id)
            if json_output:
                payload = {**_task_to_jsonable(parked), "steps": _to_jsonable(steps)}
                typer.echo(json.dumps(payload, indent=2))
            else:
                _render_task_detail(parked, steps)
            return

        overrides: dict[str, RoleRoutingConfig] = {}
        for item in model or []:
            role_name, routing = parse_role_override_spec(item)
            overrides[role_name] = routing

        updated = orchestrator.retry_task(
            task_id,
            target_stage=stage,
            note=note,
            requested_by=requested_by,
            role_overrides=overrides or None,
            worktree_recovery=worktree_recovery,
            config=cfg,
            pause_id=pause_id,
            max_corrections=max_corrections,
        )
    except (
        ValueError,
        LookupError,
        TaskNotFoundError,
        DependencyNotMetError,
        InvalidStateTransitionError,
        InvalidPipelineConfigError,
        RetryIntegrityError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if hasattr(store, "list_backlog_items"):
        BacklogService(store=store, orchestrator=orchestrator).sync_task_status(updated.task_id)
    _emit_task_output(updated, store.list_step_runs(updated.task_id), json_output=json_output)


@app.command("resolve")
def resolve_command(
    task_id: Annotated[str, typer.Argument(help="FAILED task ID resolved manually.")],
    commit: Annotated[
        str,
        typer.Option("--commit", help="Verified Git commit SHA or ref resolving the task."),
    ],
    note: Annotated[
        str | None,
        typer.Option("--note", help="Optional human resolution note stored in step_runs."),
    ] = None,
    pr_url: Annotated[
        str | None,
        typer.Option("--pr-url", help="Optional explicit commit or PR URL override."),
    ] = None,
    keep_worktree: Annotated[
        bool,
        typer.Option(
            "--keep-worktree",
            help="Keep local task worktree and factory branch instead of pruning.",
        ),
    ] = False,
    requested_by: Annotated[
        str,
        typer.Option("--requested-by", help="Operator or channel recording resolution."),
    ] = "cli",
    repo: Annotated[
        Path | None,
        typer.Option("--repo", help="Optional target repository directory."),
    ] = None,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    events_file: Annotated[
        Path | None,
        typer.Option("--events-file", help="Optional JSONL file to append lifecycle events."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit task state and step runs as JSON."),
    ] = False,
) -> None:
    """Resolve a FAILED task to COMPLETED using an external verified commit."""
    cfg = _resolve_governance_config(task_id, repo, global_config, db)
    store, orchestrator = _build_orchestrator(
        cfg, events_file=events_file, global_config=global_config
    )
    try:
        updated = orchestrator.resolve_task_manually(
            task_id,
            commit_ref=commit,
            note=note,
            pr_url=pr_url,
            prune_worktree=not keep_worktree,
            requested_by=requested_by,
            config=cfg,
        )
    except (
        ValueError,
        LookupError,
        TaskNotFoundError,
        InvalidStateTransitionError,
        InvalidPipelineConfigError,
        WorktreeError,
    ) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if updated.status == TaskStatus.COMPLETED and hasattr(store, "list_backlog_items"):
        BacklogService(store=store, orchestrator=orchestrator).sync_task_status(updated.task_id)
    _emit_task_output(updated, store.list_step_runs(updated.task_id), json_output=json_output)


@app.command("worker")
def worker_command(
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Default repository directory for base configuration."),
    ] = Path("."),
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    poll_interval: Annotated[
        float,
        typer.Option("--poll-interval", help="Polling interval in seconds when queue is empty."),
    ] = 5.0,
    once: Annotated[
        bool,
        typer.Option("--once", help="Process at most one runnable task/cycle and exit."),
    ] = False,
    max_tasks: Annotated[
        int | None,
        typer.Option("--max-tasks", help="Optional maximum number of tasks to process."),
    ] = None,
    max_cycles: Annotated[
        int | None,
        typer.Option("--max-cycles", help="Optional maximum number of polling cycles."),
    ] = None,
    recover_running: Annotated[
        bool,
        typer.Option(
            "--recover-running/--no-recover-running",
            help="Recover orphaned RUNNING tasks on startup.",
        ),
    ] = True,
    events_file: Annotated[
        Path | None,
        typer.Option("--events-file", help="Optional JSONL file to append lifecycle events."),
    ] = None,
    telegram_notify: Annotated[
        bool,
        typer.Option("--telegram-notify", help="Push lifecycle events to Telegram chats."),
    ] = False,
    poll_issues: Annotated[
        bool,
        typer.Option(
            "--poll-issues",
            help="Poll repository GitHub Issues each cycle and enqueue matching issues.",
        ),
    ] = False,
    base_ref: Annotated[
        str | None,
        typer.Option("--base-ref", help="Git ref to branch task worktrees from."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit WorkerRunSummary as JSON."),
    ] = False,
) -> None:
    """Run the continuous concurrency=1 worker daemon."""
    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    tg_client: UrllibTelegramClient | None = None
    if telegram_notify:
        token = _require_telegram_runtime(cfg)
        tg_client = UrllibTelegramClient(token, api_base_url=cfg.telegram.api_base_url)

    notifier = _build_notifier(
        events_file,
        telegram_client=tg_client,
        telegram_chat_ids=cfg.telegram.allowed_chat_ids,
    )
    store, orchestrator = _build_orchestrator(
        cfg, notifier=notifier, global_config=global_config
    )
    loader = CascadeConfigLoader()

    def _resolve_repo_config(task_repo: Path) -> FactoryConfig:
        resolved = loader.load(repo_path=task_repo, global_config_path=global_config)
        return _apply_db_override(resolved, cfg.db_path)

    issue_trigger_service = (
        IssueTriggerService(tracker=GhIssueTracker(), store=store, orchestrator=orchestrator)
        if poll_issues
        else None
    )
    worker = FactoryWorker(
        store=store,
        orchestrator=orchestrator,
        config_resolver=_resolve_repo_config,
        issue_trigger_service=issue_trigger_service,
        issue_poll_repos=[repo] if poll_issues else (),
    )

    with _stop_signal_flag() as stop_requested:
        summary = worker.run_loop(
            poll_interval_sec=poll_interval,
            max_tasks=1 if once else max_tasks,
            max_cycles=1 if once else max_cycles,
            recover_on_start=recover_running,
            poll_issues=poll_issues,
            base_ref=base_ref,
            stop_requested=stop_requested,
        )

    if json_output:
        typer.echo(json.dumps(_to_jsonable(summary), indent=2))
        return
    _render_worker_summary(summary)


def _render_telegram_summary(summary: TelegramPollSummary) -> None:
    """Render TelegramPollSummary as a Rich table."""
    table = Table(title="Telegram Bot Summary")
    table.add_column("Metric", style="cyan")
    table.add_column("Value")
    table.add_row("cycles", str(summary.cycles))
    table.add_row("updates_processed", str(summary.updates_processed))
    table.add_row("commands_executed", str(summary.commands_executed))
    table.add_row("callbacks_executed", str(summary.callbacks_executed))
    table.add_row("unauthorized_ignored", str(summary.unauthorized_ignored))
    table.add_row("errors", str(summary.errors))
    table.add_row("stopped_by_signal", str(summary.stopped_by_signal))
    table.add_row("last_update_id", str(summary.last_update_id) if summary.last_update_id else "-")
    console.print(table)


@app.command("telegram")
def telegram_command(
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Base repository directory for Telegram configuration."),
    ] = Path("."),
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    poll_timeout: Annotated[
        int | None,
        typer.Option("--poll-timeout", help="Long-polling timeout in seconds."),
    ] = None,
    once: Annotated[
        bool,
        typer.Option("--once", help="Process a single getUpdates poll cycle and exit."),
    ] = False,
    max_cycles: Annotated[
        int | None,
        typer.Option("--max-cycles", help="Optional maximum number of polling cycles."),
    ] = None,
    events_file: Annotated[
        Path | None,
        typer.Option("--events-file", help="Optional JSONL file to append lifecycle events."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit TelegramPollSummary as JSON."),
    ] = False,
) -> None:
    """Run the fail-closed bidirectional Telegram governance bot."""
    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    token = _require_telegram_runtime(cfg)
    client = UrllibTelegramClient(token, api_base_url=cfg.telegram.api_base_url)
    store, orchestrator = _build_orchestrator(
        cfg, events_file=events_file, global_config=global_config
    )
    discovery_service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=build_default_runner_registry(docker_config=cfg.docker),
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        operational_probe=SubprocessOperationalProbe(),
    )
    loader = CascadeConfigLoader()

    def _resolve_repo_config(task_repo: Path) -> FactoryConfig:
        resolved = loader.load(repo_path=task_repo, global_config_path=global_config)
        return _apply_db_override(resolved, cfg.db_path)

    service = TelegramBotService(
        client=client,
        store=store,
        orchestrator=orchestrator,
        config_resolver=_resolve_repo_config,
        allowed_chat_ids=cfg.telegram.allowed_chat_ids,
        repo_aliases=cfg.telegram.repos,
        default_repo=cfg.telegram.default_repo,
        poll_timeout_sec=(
            poll_timeout if poll_timeout is not None else cfg.telegram.poll_timeout_sec
        ),
        discovery_service=discovery_service,
        workflow_loader=FileWorkflowLoader(),
        global_workflows_dir=(global_config.parent / "workflows" if global_config else None),
    )

    with _stop_signal_flag() as stop_requested:
        summary = service.run_loop(
            max_cycles=1 if once else max_cycles,
            stop_requested=stop_requested,
        )

    if json_output:
        typer.echo(json.dumps(_to_jsonable(summary), indent=2))
        return
    _render_telegram_summary(summary)


def _render_prune_report(report: PruneReport) -> None:
    """Render a WorktreeHygieneService PruneReport as Rich tables."""
    summary_table = Table(title="Worktree Prune Summary")
    summary_table.add_column("Metric", style="cyan")
    summary_table.add_column("Value")
    summary_table.add_row("dry_run", str(report.dry_run))
    summary_table.add_row("scanned", str(report.scanned))
    summary_table.add_row("pruned", str(report.pruned))
    summary_table.add_row("skipped", str(report.skipped))
    summary_table.add_row("errors", str(report.errors))
    summary_table.add_row("artifacts_pruned", str(report.artifacts_pruned))
    summary_table.add_row("artifacts_bytes_freed", str(report.artifacts_bytes_freed))
    console.print(summary_table)

    if not report.items:
        typer.echo("No factory worktrees found.")
        return

    items_table = Table(title="Worktree Prune Items")
    items_table.add_column("Task ID", style="cyan")
    items_table.add_column("Action", style="bold")
    items_table.add_column("Reason")
    items_table.add_column("Branch")
    items_table.add_column("Worktree Path", overflow="fold")
    for item in report.items:
        items_table.add_row(
            item.task_id or "-",
            item.action,
            item.reason,
            item.branch_name,
            item.worktree_path,
        )
    console.print(items_table)


@app.command("prune")
def prune_command(
    repo: Annotated[
        list[Path] | None,
        typer.Option("--repo", help="Target repository directory (repeatable; defaults to '.')."),
    ] = None,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    older_than_days: Annotated[
        int | None,
        typer.Option(
            "--older-than-days",
            help="Retention window in days (defaults to git_sync.prune_retention_days).",
        ),
    ] = None,
    delete_branches: Annotated[
        bool,
        typer.Option("--delete-branches", help="Also delete local factory/* branches."),
    ] = False,
    include_orphans: Annotated[
        bool,
        typer.Option("--include-orphans", help="Include orphan worktrees missing from SQLite."),
    ] = False,
    force_dirty: Annotated[
        bool,
        typer.Option(
            "--force-dirty",
            help="Allow pruning dirty terminal or orphan worktrees.",
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Preview prune actions without modifying disk or git."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit PruneReport as JSON."),
    ] = False,
) -> None:
    """Safely prune expired terminal worktrees while protecting active tasks."""
    target_repos = repo if repo else [Path(".")]
    cfg = _load_effective_config(repo=target_repos[0], global_config=global_config, db=db)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    worktree_manager = GitWorktreeManager(cfg.worktree_base_dir)
    artifact_store = _build_artifact_store(cfg)
    service = WorktreeHygieneService(
        store=store,
        worktree_manager=worktree_manager,
        artifact_store=artifact_store,
    )

    retention = (
        older_than_days if older_than_days is not None else cfg.git_sync.prune_retention_days
    )
    artifact_retention = (
        older_than_days if older_than_days is not None else cfg.artifacts.retention_days
    )
    try:
        report = service.prune(
            target_repos,
            retention_days=retention,
            dry_run=dry_run,
            delete_branches=delete_branches,
            include_orphans=include_orphans,
            force_dirty=force_dirty,
            artifact_retention_days=artifact_retention,
        )
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(_to_jsonable(report), indent=2))
        return
    _render_prune_report(report)


def _render_workflows_table(profiles: tuple[WorkflowProfile, ...], active_workflow: str) -> None:
    table = Table(title="Available Workflow Profiles")
    table.add_column("Name", style="cyan")
    table.add_column("Active")
    table.add_column("Source")
    table.add_column("Stages", overflow="fold")
    table.add_column("Description", overflow="fold")
    for profile in profiles:
        stages_str = " -> ".join(s.id for s in profile.stages if s.enabled)
        table.add_row(
            profile.name,
            "*" if profile.name == active_workflow else "",
            profile.source,
            stages_str,
            profile.description or "-",
        )
    console.print(table)


@app.command("artifacts")
def artifacts_command(
    task_id: Annotated[
        str,
        typer.Argument(help="Task ID whose persisted artifacts to list."),
    ],
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Target repository directory."),
    ] = Path("."),
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit artifact metadata and resolved paths as JSON."),
    ] = False,
) -> None:
    """List persisted verification artifacts (`screenshot`, `video`, `diff`) for a task."""
    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    _require_task_with_steps(cfg.db_path, task_id)
    artifact_store = _build_artifact_store(cfg)
    try:
        persisted = artifact_store.list_artifacts(task_id)
    except ArtifactStoreError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        payload = [
            {
                "path": item.path,
                "kind": item.kind,
                "mime_type": item.mime_type,
                "size_bytes": item.size_bytes,
                "resolved_path": str(artifact_store.resolve_artifact_path(task_id, item.path)),
            }
            for item in persisted
        ]
        typer.echo(json.dumps(payload, indent=2))
        return

    if not persisted:
        typer.echo(f"No artifacts found for task '{task_id}'.")
        return

    table = Table(title=f"Artifacts for {task_id}")
    table.add_column("Path", style="cyan", overflow="fold")
    table.add_column("Kind")
    table.add_column("MIME Type")
    table.add_column("Size (B)")
    for item in persisted:
        table.add_row(
            item.path,
            item.kind,
            item.mime_type or "-",
            str(item.size_bytes) if item.size_bytes is not None else "-",
        )
    console.print(table)


@app.command("workflows")
def workflows_command(
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Target repository directory."),
    ] = Path("."),
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit workflow profiles as JSON."),
    ] = False,
) -> None:
    """List discoverable workflow profiles (`sdd`, `odd`, custom)."""
    cfg = _load_effective_config(repo=repo, global_config=global_config)
    global_wf_dir = global_config.parent / "workflows" if global_config else None
    try:
        profiles = FileWorkflowLoader().list_workflows(
            repo_path=repo,
            workflows_dir=cfg.workflows_dir,
            global_workflows_dir=global_wf_dir,
        )
    except WorkflowLoadError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        payload = [
            {**_to_jsonable(p), "active": p.name == cfg.workflow}
            for p in profiles
        ]
        typer.echo(json.dumps(payload, indent=2))
        return
    _render_workflows_table(profiles, cfg.workflow)


def _render_metrics_table(metrics: list[WorkflowMetricsSummary]) -> None:
    if not metrics:
        typer.echo("No workflow metrics recorded yet.")
        return
    table = Table(title="Workflow Metrics")
    table.add_column("Workflow", style="cyan")
    table.add_column("Tasks")
    table.add_column("OK")
    table.add_column("Fail")
    table.add_column("Active")
    table.add_column("Success %")
    table.add_column("Total Cost")
    table.add_column("Avg Cost")
    table.add_column("Tokens (In/Out/Cached)")
    table.add_column("Avg Dur (s)")
    table.add_column("Avg Steps")
    for m in metrics:
        table.add_row(
            m.workflow_name,
            str(m.total_tasks),
            str(m.completed_tasks),
            str(m.failed_tasks),
            str(m.active_tasks),
            f"{m.success_rate * 100:.1f}%",
            f"{m.total_cost_usd:.4f}",
            f"{m.avg_cost_usd:.4f}",
            f"{m.total_input_tokens}/{m.total_output_tokens}/{m.total_cached_tokens}",
            f"{m.avg_duration_sec:.2f}",
            f"{m.avg_step_runs:.2f}",
        )
    console.print(table)


@app.command("metrics")
def metrics_command(
    db: Annotated[
        Path,
        typer.Option("--db", help="Path to SQLite factory.db."),
    ] = Path("factory.db"),
    repo: Annotated[
        Path | None,
        typer.Option("--repo", help="Optional repository path filter."),
    ] = None,
    workflow: Annotated[
        str | None,
        typer.Option("--workflow", help="Optional workflow name filter."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit workflow metrics as JSON."),
    ] = False,
) -> None:
    """Compare execution metrics across workflow methodologies."""
    if not db.is_file():
        if json_output:
            typer.echo("[]")
        else:
            typer.echo("No workflow metrics recorded yet.")
        return

    store = SqliteTaskStore(db)
    store.initialize()
    repo_filter = str(repo.resolve()) if repo is not None else None
    metrics = store.get_workflow_metrics(repo_path=repo_filter, workflow_name=workflow)
    if json_output:
        typer.echo(json.dumps(_to_jsonable(metrics), indent=2))
        return
    _render_metrics_table(metrics)


@app.command("models")
def models_command(
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Target repository directory."),
    ] = Path("."),
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    set_specs: Annotated[
        list[str] | None,
        typer.Option("--set", help="Repeatable role=runner:model override to persist."),
    ] = None,
    reset: Annotated[
        bool,
        typer.Option("--reset", help="Clear persisted global role model overrides."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit model routing state as JSON."),
    ] = False,
) -> None:
    """Inspect or override persisted role -> runner:model routing."""
    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    registry = build_default_runner_registry(docker_config=cfg.docker)
    registered_runners = registry.list_runners()

    try:
        if reset:
            store.delete_runtime_setting(RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES)
        if set_specs:
            existing = deserialize_role_overrides(
                store.get_runtime_setting(RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES)
            )
            for raw_spec in set_specs:
                role, routing = parse_role_override_spec(raw_spec)
                if routing.runner not in registered_runners:
                    raise ValueError(
                        f"Unknown runner '{routing.runner}'. "
                        f"Registered: {', '.join(registered_runners) or '(none)'}"
                    )
                existing[role] = routing
            payload = serialize_role_overrides(existing)
            if payload is not None:
                store.set_runtime_setting(
                    RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ROLE_OVERRIDES, payload
                )
        eff_preset, eff_roles, sources = describe_effective_roles(
            cfg,
            repo_path=repo,
            runtime_settings=store.list_runtime_settings(),
        )
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        out = {
            "registered_runners": list(registered_runners),
            "active_preset": eff_preset,
            "model_catalog": _to_jsonable(cfg.model_catalog),
            "roles": {
                role: {
                    "runner": routing.runner,
                    "model": routing.model,
                    "source": sources.get(role, "base"),
                }
                for role, routing in sorted(eff_roles.items())
            },
        }
        typer.echo(json.dumps(out, indent=2))
        return

    summary = Table(title="Models Summary")
    summary.add_column("Field", style="cyan")
    summary.add_column("Value", overflow="fold")
    summary.add_row("registered_runners", ", ".join(registered_runners) or "(none)")
    summary.add_row("active_preset", eff_preset or "none")
    if cfg.model_catalog:
        for r_name, models in sorted(cfg.model_catalog.items()):
            summary.add_row(f"catalog.{r_name}", ", ".join(models))
    console.print(summary)

    role_table = Table(title="Effective Role Routing")
    role_table.add_column("Role", style="cyan")
    role_table.add_column("Runner")
    role_table.add_column("Model")
    role_table.add_column("Source")
    for role, routing in sorted(eff_roles.items()):
        role_table.add_row(role, routing.runner, routing.model, sources.get(role, "base"))
    console.print(role_table)


@app.command("preset")
def preset_command(
    name: Annotated[
        str | None,
        typer.Argument(help="Optional preset name to activate globally."),
    ] = None,
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Target repository directory."),
    ] = Path("."),
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    reset: Annotated[
        bool,
        typer.Option("--reset", help="Clear persisted global active_preset override."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit presets and active preset as JSON."),
    ] = False,
) -> None:
    """List, activate, or reset named model presets."""
    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    try:
        if reset:
            store.delete_runtime_setting(RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ACTIVE_PRESET)
        elif name is not None:
            if name not in cfg.presets:
                available = ", ".join(sorted(cfg.presets)) or "(none)"
                raise ValueError(f"Unknown preset '{name}'. Available: {available}")
            store.set_runtime_setting(
                RUNTIME_SCOPE_GLOBAL, RUNTIME_KEY_ACTIVE_PRESET, json.dumps(name)
            )
        eff_preset, eff_roles, _sources = describe_effective_roles(
            cfg,
            repo_path=repo,
            runtime_settings=store.list_runtime_settings(),
        )
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        payload = {
            "active_preset": eff_preset,
            "presets": _to_jsonable(cfg.presets),
            "effective_roles": _to_jsonable(eff_roles),
        }
        typer.echo(json.dumps(payload, indent=2))
        return

    if not cfg.presets:
        typer.echo("No presets configured.")
        return

    table = Table(title=f"Model Presets (active: {eff_preset or 'none'})")
    table.add_column("Preset", style="cyan")
    table.add_column("Active")
    table.add_column("Description")
    table.add_column("Roles", overflow="fold")
    for p_name, preset in sorted(cfg.presets.items()):
        roles_str = ", ".join(
            f"{r}={rc.runner}:{rc.model}" for r, rc in sorted(preset.roles.items())
        )
        table.add_row(
            p_name,
            "*" if p_name == eff_preset else "",
            preset.description or "-",
            roles_str or "-",
        )
    console.print(table)


def _render_issue_sync_report(report: IssueSyncReport) -> None:
    """Render IssueSyncReport summary and per-issue actions as Rich tables."""
    summary = Table(title=f"Issue Sync ({'DRY RUN' if report.dry_run else 'LIVE'})")
    summary.add_column("Metric", style="cyan")
    summary.add_column("Value")
    summary.add_row("repo_path", report.repo_path)
    summary.add_row("trigger_label", report.trigger_label)
    summary.add_row("scanned", str(report.scanned))
    summary.add_row("enqueued", str(report.enqueued))
    summary.add_row("would_enqueue", str(report.would_enqueue))
    summary.add_row("skipped_duplicate", str(report.skipped_duplicate))
    summary.add_row("skipped_already_queued", str(report.skipped_already_queued))
    summary.add_row("errors", str(report.errors))
    console.print(summary)

    if report.items:
        items_table = Table(title="Synced Issues")
        items_table.add_column("Issue", style="cyan")
        items_table.add_column("Action")
        items_table.add_column("Task ID")
        items_table.add_column("Title", overflow="fold")
        items_table.add_column("Reason", overflow="fold")
        for item in report.items:
            items_table.add_row(
                f"#{item.issue_number}",
                item.action,
                item.task_id or "-",
                item.issue_title,
                item.reason or "-",
            )
        console.print(items_table)


@issues_app.command("sync")
def issues_sync_command(
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Target repository directory."),
    ] = Path("."),
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Preview matching issues without mutating DB or GitHub."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit IssueSyncReport as JSON."),
    ] = False,
) -> None:
    """Poll open GitHub Issues matching trigger_label and enqueue one task per issue."""
    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    store, orchestrator = _build_orchestrator(cfg, global_config=global_config)
    service = IssueTriggerService(
        tracker=GhIssueTracker(),
        store=store,
        orchestrator=orchestrator,
    )
    try:
        report = service.sync_repo(repo, cfg, dry_run=dry_run)
    except (IssueTrackerError, WorkflowLoadError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(_to_jsonable(report), indent=2))
        return
    _render_issue_sync_report(report)


def _resolve_backlog_repo(
    cfg: FactoryConfig,
    repo: str,
) -> tuple[str, Path]:
    """Resolve a backlog repo alias or local path into (repo_alias, resolved_path)."""
    cleaned = repo.strip()
    if not cleaned:
        raise ValueError("--repo must not be empty.")
    known_repos = {**cfg.telegram.repos, **cfg.web.repos}
    if cleaned in known_repos:
        return cleaned, known_repos[cleaned].resolve()
    candidate = Path(cleaned)
    if candidate.is_dir():
        resolved = candidate.resolve()
        # Prefer web.repos over telegram.repos on alias/path collisions, matching web_api.py
        prioritized_repos = [
            *cfg.web.repos.items(),
            *(
                (alias, configured_path)
                for alias, configured_path in cfg.telegram.repos.items()
                if alias not in cfg.web.repos
            ),
        ]
        for alias, configured_path in prioritized_repos:
            try:
                if configured_path.resolve() == resolved:
                    return alias, resolved
            except OSError:
                continue
        if resolved.name in known_repos:
            raise ValueError(
                f"Repository alias conflict: directory name '{resolved.name}' is already "
                f"configured for '{known_repos[resolved.name].resolve()}', not '{resolved}'."
            )
        return resolved.name, resolved
    cwd_resolved = Path(".").resolve()
    if cwd_resolved.name == cleaned:
        return cleaned, cwd_resolved
    available = ", ".join(sorted(known_repos)) or "(none configured)"
    raise ValueError(
        f"Unknown repo alias '{cleaned}'. Configured aliases: {available} "
        "(or pass a valid directory path)."
    )


def _build_backlog_service(
    *,
    global_config: Path | None,
    db: Path | None,
    repo_dir: Path | None = None,
) -> tuple[FactoryConfig, BacklogService]:
    cfg = _load_effective_config(
        repo=repo_dir or Path("."),
        global_config=global_config,
        db=db,
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    return cfg, BacklogService(store=store)


def _render_backlog_list(items: list[BacklogItemRecord]) -> None:
    if not items:
        typer.echo("No backlog items found.")
        return
    table = Table(title="Backlog Items")
    table.add_column("ID", style="cyan", overflow="fold")
    table.add_column("Repo")
    table.add_column("Kind")
    table.add_column("Prio")
    table.add_column("Status", style="bold")
    table.add_column("Parent")
    table.add_column("Title", overflow="fold")
    for item in items:
        table.add_row(
            item.item_id,
            item.repo_alias,
            item.kind.value,
            item.priority.value,
            item.status.value,
            item.parent_id or "-",
            item.title,
        )
    console.print(table)


@backlog_app.command("list")
def backlog_list_command(
    repo: Annotated[
        str | None,
        typer.Option("--repo", help="Optional repository alias filter."),
    ] = None,
    status_filter: Annotated[
        BacklogItemStatus | None,
        typer.Option("--status", help="Filter by BacklogItemStatus."),
    ] = None,
    kind_filter: Annotated[
        BacklogItemKind | None,
        typer.Option("--kind", help="Filter by kind (feature|phase)."),
    ] = None,
    include_archived: Annotated[
        bool,
        typer.Option("--include-archived", help="Include ARCHIVED items."),
    ] = False,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit JSON output."),
    ] = False,
) -> None:
    """List backlog phases and feature specs."""
    _, svc = _build_backlog_service(global_config=global_config, db=db)
    alias_filter = repo.strip() if repo is not None and repo.strip() else None
    items = svc.list_items(
        repo_alias=alias_filter,
        status=status_filter,
        kind=kind_filter,
        include_archived=include_archived,
    )
    if json_output:
        typer.echo(json.dumps([_to_jsonable(item) for item in items], indent=2))
        return
    _render_backlog_list(items)


@backlog_app.command("add")
def backlog_add_command(
    repo: Annotated[
        str,
        typer.Option("--repo", help="Repository alias (from factory.yaml) or directory path."),
    ],
    title: Annotated[
        str,
        typer.Option("--title", help="Title for the backlog item."),
    ],
    kind: Annotated[
        BacklogItemKind,
        typer.Option("--kind", help="Item kind: feature or phase."),
    ] = BacklogItemKind.FEATURE,
    parent: Annotated[
        str | None,
        typer.Option("--parent", help="Optional parent phase item_id."),
    ] = None,
    priority: Annotated[
        BacklogPriority,
        typer.Option("--priority", help="Priority P0..P3."),
    ] = BacklogPriority.P2,
    summary: Annotated[
        str,
        typer.Option("--summary", help="Short summary."),
    ] = "",
    details_file: Annotated[
        Path | None,
        typer.Option("--details-file", help="Optional Markdown file for details_md."),
    ] = None,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit JSON output."),
    ] = False,
) -> None:
    """Add a new phase or feature spec to the backlog."""
    cfg, svc = _build_backlog_service(global_config=global_config, db=db)
    details_md = ""
    if details_file is not None:
        if not details_file.is_file():
            typer.echo(f"Error: Details file not found: '{details_file}'.", err=True)
            raise typer.Exit(code=1)
        details_md = details_file.read_text(encoding="utf-8")
    try:
        repo_alias, repo_path = _resolve_backlog_repo(cfg, repo)
        created = svc.create_item(
            repo_alias=repo_alias,
            repo_path=repo_path,
            title=title,
            kind=kind,
            parent_id=parent,
            priority=priority,
            summary=summary,
            details_md=details_md,
        )
    except (ValueError, BacklogItemNotFoundError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(_to_jsonable(created), indent=2))
        return
    typer.echo(f"Created {created.kind.value} {created.item_id}: {created.title}")


@backlog_app.command("show")
def backlog_show_command(
    item_id: Annotated[str, typer.Argument(help="Backlog item id (bl-...).")],
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit JSON output."),
    ] = False,
) -> None:
    """Show details for a single backlog item."""
    _, svc = _build_backlog_service(global_config=global_config, db=db)
    try:
        item = svc.get_item(item_id)
    except BacklogItemNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(_to_jsonable(item), indent=2))
        return
    typer.echo(f"{item.item_id} [{item.kind.value}] [{item.priority.value}] [{item.status.value}]")
    typer.echo(f"Repo: {item.repo_alias} ({item.repo_path})")
    typer.echo(f"Title: {item.title}")
    if item.parent_id:
        typer.echo(f"Parent: {item.parent_id}")
    if item.summary:
        typer.echo(f"Summary: {item.summary}")
    if item.details_md:
        typer.echo("")
        typer.echo(item.details_md)


@backlog_app.command("repair-link")
def backlog_repair_link_command(
    item_id: Annotated[str, typer.Argument(help="Ficha a contrastar con su sesión de Discovery.")],
    db: Annotated[Path, typer.Option("--db", help="Base SQLite existente que se va a revisar.")],
    apply: Annotated[
        bool, typer.Option("--apply", help="Restaurar solo el vínculo comprobado.")
    ] = False,
    json_output: Annotated[bool, typer.Option("--json", help="Emitir JSON.")] = False,
) -> None:
    """Diagnosticar una ficha sin enlazar. Por defecto no modifica la base."""
    try:
        # Do not initialize or migrate the database on a diagnostic command.
        result = SqliteTaskStore(db).repair_backlog_link(item_id, apply=apply)
    except (LookupError, ValueError) as exc:
        if json_output:
            typer.echo(json.dumps({"item_id": item_id, "action": "blocked", "reason": str(exc)}))
        else:
            typer.echo(f"Reparación bloqueada. {exc}", err=True)
        raise typer.Exit(1) from exc
    if json_output:
        typer.echo(json.dumps(_to_jsonable(result), indent=2))
        return
    message = {
        "would_link": "Simulación. Usa --apply para restaurar el vínculo.",
        "linked": "Vínculo restaurado.",
        "unchanged": "El vínculo ya existe.",
    }[result.action]
    typer.echo(
        f"{result.item_id} [{result.item_status.value}] → {result.session_id} → "
        f"{result.task_id} [{result.task_status.value}]. {message}"
    )


@backlog_app.command("remove")
def backlog_remove_command(
    item_id: Annotated[str, typer.Argument(help="Backlog item id (bl-...).")],
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit JSON output."),
    ] = False,
) -> None:
    """Delete a backlog item (and cascaded child specs if it is a phase)."""
    _, svc = _build_backlog_service(global_config=global_config, db=db)
    try:
        deleted = svc.delete_item(item_id)
    except BacklogItemNotFoundError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps({"item_id": item_id, "deleted_count": deleted}, indent=2))
        return
    typer.echo(f"Deleted {deleted} backlog item(s) starting at {item_id}.")


@backlog_app.command("import")
def backlog_import_command(
    repo: Annotated[
        str,
        typer.Option("--repo", help="Repository alias or directory path."),
    ],
    file: Annotated[
        Path | None,
        typer.Option("--file", help="Optional repo-relative/local Markdown file path."),
    ] = None,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit JSON output."),
    ] = False,
) -> None:
    """Import items idempotently from docs/brain/backlog.md (read-only)."""
    cfg, svc = _build_backlog_service(global_config=global_config, db=db)
    try:
        repo_alias, repo_path = _resolve_backlog_repo(cfg, repo)
        report = svc.import_from_markdown(repo_alias, repo_path, file_path=file)
    except (ValueError, FileNotFoundError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(json.dumps(_to_jsonable(report), indent=2))
        return
    typer.echo(
        f"Imported {report.created} item(s) and updated {report.updated} item(s) "
        f"from {report.file_path} (scanned={report.scanned}, skipped={report.skipped_existing}, "
        f"conflicts={report.conflicted})."
    )
    for conflict in report.conflicts:
        fields = ", ".join(conflict.fields)
        typer.echo(
            f"CONFLICT {conflict.source_key} ({conflict.item_id}) [{fields}]: "
            f"se conserva kband ('{conflict.title}')."
        )


@backlog_app.command("export")
def backlog_export_command(
    repo: Annotated[
        str,
        typer.Option("--repo", help="Repository alias or directory path."),
    ],
    file: Annotated[
        Path | None,
        typer.Option("--file", help="Optional repo-relative/local output Markdown file path."),
    ] = None,
    include_archived: Annotated[
        bool,
        typer.Option("--include-archived", help="Include ARCHIVED items."),
    ] = False,
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit JSON output."),
    ] = False,
) -> None:
    """Export repository backlog snapshot to docs/brain/backlog.md."""
    cfg, svc = _build_backlog_service(global_config=global_config, db=db)
    try:
        repo_alias, repo_path = _resolve_backlog_repo(cfg, repo)
        output_path = svc.export_to_markdown(
            repo_alias,
            repo_path,
            file_path=file,
            include_archived=include_archived,
        )
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if json_output:
        typer.echo(
            json.dumps({"repo_alias": repo_alias, "file_path": str(output_path)}, indent=2)
        )
        return
    typer.echo(f"Exported backlog for '{repo_alias}' to {output_path}.")


@app.command("serve")
def serve_command(
    repo: Annotated[
        Path,
        typer.Option("--repo", help="Base repository directory for configuration."),
    ] = Path("."),
    global_config: Annotated[
        Path | None,
        typer.Option("--global-config", help="Optional global factory.yaml path."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Optional SQLite factory.db override."),
    ] = None,
    host: Annotated[
        str | None,
        typer.Option("--host", help="Bind host override (default from web.host)."),
    ] = None,
    port: Annotated[
        int | None,
        typer.Option("--port", help="Bind port override (default from web.port)."),
    ] = None,
    static_dir: Annotated[
        Path | None,
        typer.Option("--static-dir", help="Optional built SPA directory containing index.html."),
    ] = None,
    insecure_dev: Annotated[
        bool,
        typer.Option(
            "--insecure-dev",
            help="Allow running without token strictly on loopback interfaces.",
        ),
    ] = False,
) -> None:
    """Start the fail-closed Compass Control Center HTTP/SSE server."""
    try:
        import uvicorn

        from compass_factory.adapters.chat_proxy import link_from_env
        from compass_factory.adapters.web_api import (
            WebAppContext,
            WebAuthConfigError,
            create_web_app,
        )
    except ImportError as exc:
        typer.echo(
            'Error: Web dependencies are not installed. Run: pip install -e ".[web]"',
            err=True,
        )
        raise typer.Exit(code=1) from exc

    cfg = _load_effective_config(repo=repo, global_config=global_config, db=db)
    effective_host = host.strip() if host is not None else cfg.web.host
    effective_port = port if port is not None else cfg.web.port
    if not effective_host:
        typer.echo("Error: --host must not be empty.", err=True)
        raise typer.Exit(code=1)
    if effective_port < 1 or effective_port > 65535:
        typer.echo("Error: --port must be between 1 and 65535.", err=True)
        raise typer.Exit(code=1)

    effective_static = static_dir.resolve() if static_dir is not None else cfg.web.static_dir
    effective_web = replace(
        cfg.web,
        host=effective_host,
        port=effective_port,
        static_dir=effective_static,
    )
    effective_cfg = replace(cfg, web=effective_web)

    events_path = effective_web.events_path or (effective_cfg.db_path.parent / "events.jsonl")
    live_logs_dir = effective_web.live_logs_dir or (effective_cfg.db_path.parent / "live_logs")
    live_log_sink = JsonlLiveLogSink(live_logs_dir)
    tg_client: UrllibTelegramClient | None = None
    if effective_cfg.telegram.allowed_chat_ids:
        tg_token = os.environ.get(effective_cfg.telegram.bot_token_env, "").strip()
        if tg_token:
            tg_client = UrllibTelegramClient(
                tg_token, api_base_url=effective_cfg.telegram.api_base_url
            )
    notifier = _build_notifier(
        events_path,
        telegram_client=tg_client,
        telegram_chat_ids=effective_cfg.telegram.allowed_chat_ids if tg_client else (),
    )
    store, orchestrator = _build_orchestrator(
        effective_cfg,
        notifier=notifier,
        global_config=global_config,
        live_log_sink=live_log_sink,
    )
    worktree_mgr = GitWorktreeManager(effective_cfg.worktree_base_dir)
    runner_registry = build_default_runner_registry(docker_config=effective_cfg.docker)
    discovery_service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=runner_registry,
        worktree_manager=worktree_mgr,
        notifier=notifier,
        operational_probe=SubprocessOperationalProbe(),
    )
    backlog_service = BacklogService(
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery_service,
        notifier=notifier,
    )

    auth_token = os.environ.get(effective_web.token_env, "").strip() or None
    try:
        chat = link_from_env(os.environ)
    except ValueError as exc:
        # A mistake in the chat settings must not leave the factory without its control center.
        typer.echo(f"Warning: chat disabled: {exc}.", err=True)
        chat = None
    if chat is not None and insecure_dev:
        typer.echo(
            "Warning: with --insecure-dev, anything running on this machine can use kband, "
            "including a chat agent that escaped its own rules.",
            err=True,
        )
    ctx = WebAppContext(
        config=effective_cfg,
        config_loader=CascadeConfigLoader(),
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery_service,
        artifact_store=_build_artifact_store(effective_cfg),
        live_log_sink=live_log_sink,
        workflow_loader=FileWorkflowLoader(),
        worktree_manager=worktree_mgr,
        events_path=events_path,
        auth_token=auth_token,
        insecure_dev=insecure_dev,
        global_config_path=global_config,
        backlog_service=backlog_service,
        chat=chat,
        notifier=notifier,
    )
    try:
        web_app = create_web_app(ctx)
    except WebAuthConfigError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    # SSE clients can stay connected indefinitely during a release. Let them
    # reconnect to the next version instead of waiting for systemd's hard stop.
    uvicorn.run(
        web_app,
        host=effective_host,
        port=effective_port,
        log_level="info",
        timeout_graceful_shutdown=10,
    )


@app.command("chat-login")
def chat_login_command(
    agent: Annotated[str, typer.Argument(help="codex, or claude with a key of its API.")],
    data_dir: Annotated[
        Path, typer.Option("--data-dir", help="The private directory of the chat service.")
    ],
    agents_dir: Annotated[
        Path,
        typer.Option(
            "--agents-dir", envvar="COMPASS_CHAT_AGENTS", help="Where the agents are installed."
        ),
    ],
) -> None:
    """Give an agent of the chat its account from here. From the chat all can be connected."""
    from compass_factory.adapters import chat_installed

    installed = chat_installed.INSTALLED.get(agent) if agent != "agy" else None
    folder = agents_dir.expanduser().resolve() / agent
    home = data_dir.expanduser().resolve() / f"{agent}-home"
    if installed is None or not installed.installed(folder):
        typer.echo(f"Error: '{agent}' no está instalado en {agents_dir}.", err=True)
        raise typer.Exit(code=1)
    if agent == "codex":
        if chat_installed.codex_login(folder, home):
            typer.echo("Error: Codex no ha terminado la entrada.", err=True)
            raise typer.Exit(code=1)
    else:
        if sys.stdin.isatty():
            typer.echo("Una clave de API. La suscripción se conecta desde el chat.")
            key = typer.prompt("Clave", hide_input=True).strip()
        else:
            key = sys.stdin.readline().strip()
        if not re.fullmatch(r"[\x21-\x7e]{20,500}", key):
            typer.echo("Error: eso no parece una clave.", err=True)
            raise typer.Exit(code=1)
        chat_installed.claude_key(home, key)
    typer.echo(f"{installed.label} ya se puede elegir en el chat.")


@app.command("chat-serve")
def chat_serve_command(
    repo: Annotated[
        list[str],
        typer.Option("--repo", help="Repository the chat can read, as alias=path. Repeatable."),
    ],
    data_dir: Annotated[
        Path,
        typer.Option("--data-dir", help="Private directory for threads and the agent home."),
    ],
    host: Annotated[str, typer.Option("--host", help="Loopback address.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", min=1, max=65535)] = 8788,
    max_live: Annotated[
        int, typer.Option("--max-live", min=1, help="Agents running at the same time.")
    ] = 1,
    idle_close: Annotated[
        float, typer.Option("--idle-close", min=1, help="Seconds before closing an idle agent.")
    ] = 120,
    silence: Annotated[
        float, typer.Option("--silence", min=1, help="Seconds without news before giving up.")
    ] = 300,
    agents_dir: Annotated[
        Path | None,
        typer.Option(
            "--agents-dir",
            envvar="COMPASS_CHAT_AGENTS",
            help="Where codex/, claude/ and agy/ are installed. No agent may be able to write it.",
        ),
    ] = None,
    model: Annotated[
        list[str] | None, typer.Option("--model", help="agent=model, instead of the cheapest one.")
    ] = None,
) -> None:
    """Start the chat service. kband relays to it when COMPASS_CHAT_URL is set."""
    try:
        import uvicorn

        from compass_factory.adapters import chat_agents, chat_installed, chat_login, chat_service
    except ImportError as exc:
        typer.echo(
            'Error: Web dependencies are not installed. Run: pip install -e ".[web]"', err=True
        )
        raise typer.Exit(code=1) from exc
    from compass_factory.core.chat import ChatLimits

    def fail(message: str) -> typer.Exit:
        typer.echo(f"Error: {message}", err=True)
        return typer.Exit(code=1)

    token = os.environ.get("COMPASS_CHAT_TOKEN", "").strip()
    if len(token) < chat_service.MIN_TOKEN:
        raise fail(f"COMPASS_CHAT_TOKEN needs at least {chat_service.MIN_TOKEN} characters.")
    if host not in chat_service.LOOPBACK:
        raise fail("the chat service only listens on a loopback address.")
    repos: dict[str, Path] = {}
    for entry in repo:
        alias, separator, raw_path = entry.partition("=")
        if not separator or not alias.strip() or not raw_path.strip():
            raise fail("--repo must be alias=path.")
        path = Path(raw_path.strip()).expanduser().resolve()
        if not path.is_dir():
            raise fail(f"repository '{alias.strip()}' is not a directory.")
        repos[alias.strip()] = path

    data_dir = data_dir.expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    agents = {}
    opencode = chat_agents.find_opencode()
    if opencode is None:
        typer.echo("Warning: opencode was not found; the chat has no agents.", err=True)
    else:
        prepared = data_dir / "opencode-config"
        warning = chat_agents.prepare_opencode(opencode, prepared)
        if warning:
            typer.echo(f"Warning: {warning}", err=True)
        agents["opencode"] = chat_agents.opencode_agent(opencode, data_dir / "agent-home", prepared)

    models = dict(entry.split("=", 1) for entry in model or [] if "=" in entry)
    known = chat_installed.INSTALLED
    if len(models) != len(model or []) or not models.keys() <= known.keys():
        raise fail(f"--model must be agent=model, with one of: {', '.join(known)}.")
    accounts = {}
    for name, installed in known.items() if agents_dir else ():
        folder, home = agents_dir.expanduser().resolve() / name, data_dir / f"{name}-home"
        agent = installed.agent(folder, home, models.get(name, ""))
        if agent is not None:
            agents[name] = agent
            accounts[name] = chat_login.Account(installed, folder, home)

    limits = ChatLimits(max_live=max_live, idle_close=idle_close, silence_timeout=silence)
    uvicorn.run(
        chat_service.create_chat_app(
            lambda: chat_service.build_chat_engine(data_dir, agents, repos, limits),
            token,
            data_dir / "push-key.pem",
            accounts,
        ),
        host=host,
        port=port,
        log_level="info",
        timeout_graceful_shutdown=3,
    )
