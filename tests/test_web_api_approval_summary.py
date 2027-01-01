"""Web API contract tests for deterministic approval_summary on GET /api/tasks/{id}."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.notifiers import JsonlFileNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.web_api import WebAppContext, create_web_app
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES
from compass_factory.core.models import (
    ArtifactsConfig,
    CheckEvidenceItem,
    FactoryConfig,
    RiskLevel,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StepRunInput,
    TamperingReport,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
    VerificationEvidence,
    WebConfig,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.verification import serialize_verification_evidence

TEST_TOKEN = "test-secret-token-0123456789abcdef"


class _CountingStubRunner:
    def __init__(self, name: str) -> None:
        self.name = name
        self.calls = 0

    def run(self, request: RunRequest) -> RunResult:
        self.calls += 1
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="ok",
            runner=self.name,
            model=request.model,
        )


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    (repo_path / "app.py").write_text("print('hello')\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )


def _build_context(tmp_path: Path) -> tuple[WebAppContext, TestClient, Path, _CountingStubRunner]:
    repo_path = tmp_path / "repo"
    _init_git_repo(repo_path)

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    db_path = state_dir / "factory.db"
    events_path = state_dir / "events.jsonl"
    live_logs_dir = state_dir / "live_logs"
    artifacts_dir = state_dir / "artifacts"
    worktrees_dir = tmp_path / "worktrees"

    store = SqliteTaskStore(db_path)
    store.initialize()

    runner = _CountingStubRunner("fake")
    registry = RunnerRegistry()
    registry.register("fake", runner)

    config = FactoryConfig(
        db_path=db_path,
        worktree_base_dir=worktrees_dir,
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="true", e2e_cmd="N/A"),
        roles={
            "spec_writer": RoleRoutingConfig(runner="fake", model="m1"),
            "builder": RoleRoutingConfig(runner="fake", model="m1"),
            "auditor": RoleRoutingConfig(runner="fake", model="m1"),
            "discovery": RoleRoutingConfig(runner="fake", model="m1"),
        },
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(),
        artifacts=ArtifactsConfig(root_dir=artifacts_dir),
        web=WebConfig(
            host="127.0.0.1",
            port=8787,
            cookie_secure=False,
            events_path=events_path,
            live_logs_dir=live_logs_dir,
            repos={"demo": repo_path},
        ),
    )

    worktree_manager = GitWorktreeManager(config.worktree_base_dir)
    artifact_store = LocalArtifactStore(config.artifacts)
    live_log_sink = JsonlLiveLogSink(live_logs_dir)
    notifier = JsonlFileNotifier(events_path)
    workflow_loader = FileWorkflowLoader()
    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=worktree_manager,
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
        workflow_loader=workflow_loader,
        artifact_store=artifact_store,
        live_log_sink=live_log_sink,
    )
    discovery = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=worktree_manager,
        notifier=notifier,
    )
    ctx = WebAppContext(
        config=config,
        config_loader=CascadeConfigLoader(),
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery,
        artifact_store=artifact_store,
        live_log_sink=live_log_sink,
        workflow_loader=workflow_loader,
        worktree_manager=worktree_manager,
        events_path=events_path,
        auth_token=TEST_TOKEN,
        insecure_dev=False,
    )
    app = create_web_app(ctx)
    return ctx, TestClient(app), repo_path, runner


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_TOKEN}"}


def test_task_detail_returns_deterministic_approval_summary_without_llm_calls(
    tmp_path: Path,
) -> None:
    ctx, client, repo_path, runner = _build_context(tmp_path)
    task = ctx.store.create_task(
        task_id="task-summary-1",
        repo_path=str(repo_path),
        title="Aprobación comprensible en kband",
        workflow_name="compass-odd",
    )
    evidence = VerificationEvidence(
        stage_id="verify",
        checks=(
            CheckEvidenceItem(
                command="pytest -q",
                passed=True,
                exit_code=0,
                duration_sec=1.2,
                error_excerpt=None,
            ),
            CheckEvidenceItem(
                command="ruff check src tests",
                passed=True,
                exit_code=0,
                duration_sec=0.4,
                error_excerpt=None,
            ),
        ),
        all_checks_passed=True,
        tampering=TamperingReport(
            flagged=True,
            modified_test_files=("tests/test_existing.py",),
            reasons=(
                "destructive edit in pre-existing test file: tests/test_existing.py (-3 lines)",
            ),
        ),
        risk_level=RiskLevel.HIGH_RISK,
        triggered_risk_rules=(
            "max_diff_lines:480>400",
            "test_tampering:destructive edit in pre-existing test file: "
            "tests/test_existing.py (-3 lines)",
            "custom_rule:extra",
        ),
        recorded_at="2026-12-16T11:02:00+00:00",
    )
    ctx.store.record_step_run(
        task.task_id,
        StepRunInput(
            stage_id="build",
            role="builder",
            runner="fake",
            model="m1",
            status="success",
            summary=(
                "[capture:aprobacion-movil]\n"
                "Añade resumen ejecutivo de riesgo y dictamen del Auditor."
            ),
        ),
    )
    ctx.store.record_step_run(
        task.task_id,
        StepRunInput(
            stage_id="verify",
            runner="subprocess_checker",
            status="success",
        ),
    )
    ctx.store.record_step_run(
        task.task_id,
        StepRunInput(
            stage_id="code_audit",
            role="auditor",
            runner="fake",
            model="m1",
            status="success",
            summary="VERDICT: APPROVED",
        ),
    )
    ctx.store.save_verification_evidence(
        task.task_id,
        serialize_verification_evidence(evidence),
    )
    ctx.store.transition_task(
        task.task_id,
        TaskStatus.RUNNING,
        current_stage="verify",
    )
    ctx.store.transition_task(
        task.task_id,
        TaskStatus.AWAITING_APPROVAL,
        current_stage="risk_gate",
    )

    resp1 = client.get(f"/api/tasks/{task.task_id}", headers=_headers())
    resp2 = client.get(f"/api/tasks/{task.task_id}", headers=_headers())
    assert resp1.status_code == 200
    assert resp2.status_code == 200

    body1 = resp1.json()
    body2 = resp2.json()
    assert body1["approval_summary"] == body2["approval_summary"]
    assert runner.calls == 0

    summary = body1["approval_summary"]
    assert summary["change_summary_missing"] is False
    assert "resumen ejecutivo" in summary["change_summary"]
    assert "[capture:" not in summary["change_summary"]
    assert summary["risk_level"] == "high_risk"
    assert [r["code"] for r in summary["risk_rules"]] == [
        "max_diff_lines:480>400",
        "test_tampering:destructive edit in pre-existing test file: "
        "tests/test_existing.py (-3 lines)",
        "custom_rule:extra",
    ]
    assert "480" in summary["risk_rules"][0]["explanation"]
    assert "custom_rule:extra" in summary["risk_rules"][2]["explanation"]
    assert summary["checks"]["passed_count"] == 2
    assert summary["checks"]["failed_count"] == 0
    assert summary["checks"]["passed_commands"] == ["pytest -q", "ruff check src tests"]
    assert summary["tampering_flagged"] is True
    assert summary["tampering_audit"]["status"] == "approved"
    assert summary["tampering_audit"]["stage_id"] == "code_audit"

    # Legacy fields remain intact
    for expected_key in (
        "task",
        "step_runs",
        "verification_evidence",
        "pending_decision",
        "artifacts",
        "evidence_stale",
        "retry_diagnostics",
    ):
        assert expected_key in body1


def test_task_detail_handles_historical_and_missing_receipts_and_successive_audits(
    tmp_path: Path,
) -> None:
    ctx, client, repo_path, runner = _build_context(tmp_path)

    # 1. Task with no verification receipt and no build step
    empty_task = ctx.store.create_task(
        task_id="task-empty-1",
        repo_path=str(repo_path),
        title="Tarea sin recibo",
        workflow_name="sdd",
    )
    resp_empty = client.get(f"/api/tasks/{empty_task.task_id}", headers=_headers())
    assert resp_empty.status_code == 200
    body_empty = resp_empty.json()
    assert body_empty["verification_evidence"] is None
    assert body_empty["approval_summary"]["change_summary_missing"] is True
    assert "Tarea sin recibo" in body_empty["approval_summary"]["change_summary"]
    assert body_empty["approval_summary"]["checks"]["summary"] == "Sin comprobaciones registradas"
    assert body_empty["approval_summary"]["tampering_audit"] is None

    # 2. Historical partial JSON receipt + successive audits (approved then failure)
    hist_task = ctx.store.create_task(
        task_id="task-hist-1",
        repo_path=str(repo_path),
        title="Tarea histórica",
        workflow_name="sdd",
    )
    historical_receipt = {
        "stage_id": "check",
        "checks": [],
        "all_checks_passed": True,
        "tampering": {
            "flagged": True,
            "reasons": ["deleted test file: tests/test_old.py"],
        },
        "risk_level": "high_risk",
        "triggered_risk_rules": ["test_tampering:deleted test file: tests/test_old.py"],
    }
    ctx.store.save_verification_evidence(
        hist_task.task_id,
        json.dumps(historical_receipt),
    )
    ctx.store.record_step_run(
        hist_task.task_id,
        StepRunInput(stage_id="check", status="success"),
    )
    ctx.store.record_step_run(
        hist_task.task_id,
        StepRunInput(
            stage_id="code_audit",
            role="auditor",
            status="success",
            summary="VERDICT: APPROVED",
        ),
    )
    ctx.store.record_step_run(
        hist_task.task_id,
        StepRunInput(
            stage_id="review",
            role="auditor",
            status="failure",
            exit_code=0,
            summary="VERDICT: REQUEST_CHANGES",
        ),
    )
    ctx.store.record_step_run(
        hist_task.task_id,
        StepRunInput(
            stage_id="review",
            runner="human_governance",
            status="approved",
            summary="Human override",
        ),
    )

    resp_hist = client.get(f"/api/tasks/{hist_task.task_id}", headers=_headers())
    assert resp_hist.status_code == 200
    summary = resp_hist.json()["approval_summary"]
    assert summary["checks"]["summary"] == "Sin comprobaciones registradas"
    assert summary["tampering_audit"]["status"] == "changes_requested"
    assert summary["tampering_audit"]["stage_id"] == "review"
    assert runner.calls == 0


def test_task_detail_prefers_clean_consolidate_change_summary(tmp_path: Path) -> None:
    ctx, client, repo_path, runner = _build_context(tmp_path)
    task = ctx.store.create_task(
        task_id="task-consolidate-1",
        repo_path=str(repo_path),
        title="Resumen consolidado",
        workflow_name="odd",
    )
    ctx.store.record_step_run(
        task.task_id,
        StepRunInput(
            stage_id="implement",
            role="builder",
            runner="fake",
            status="success",
            summary="Corrección final de auditoría. Risk: item 3 (detalle interno)",
        ),
    )
    ctx.store.record_step_run(
        task.task_id,
        StepRunInput(
            stage_id="consolidate",
            role="consolidator",
            runner="fake",
            status="success",
            summary="Entrega consolidada: tope único de 10 llamadas por tarea.",
        ),
    )
    response = client.get(f"/api/tasks/{task.task_id}", headers=_headers())
    assert response.status_code == 200
    summary = response.json()["approval_summary"]
    assert summary["change_summary_missing"] is False
    assert summary["change_summary"] == (
        "Entrega consolidada: tope único de 10 llamadas por tarea."
    )
    assert runner.calls == 0


def test_task_detail_classifies_check_failures_per_step_run(tmp_path: Path) -> None:
    ctx, client, repo_path, _runner = _build_context(tmp_path)
    task = ctx.store.create_task(
        task_id="task-causes-1",
        repo_path=str(repo_path),
        title="Causas por etapa fallida",
        workflow_name="odd",
    )
    records = (
        # Interleaved unrelated stage with a failing exit must keep no cause.
        StepRunInput(
            stage_id="build",
            role="builder",
            runner="opencode",
            model="m1",
            attempt=1,
            exit_code=1,
            status="failure",
            error="exit 127 connection refused",
        ),
        StepRunInput(
            stage_id="check",
            runner="subprocess_checker",
            attempt=1,
            exit_code=127,
            status="failure",
            error="bash: pytest: command not found",
        ),
        StepRunInput(
            stage_id="verify",
            runner="docker_checker",
            attempt=1,
            exit_code=-1,
            status="failure",
            error="killed by signal",
        ),
        StepRunInput(
            stage_id="check",
            runner="subprocess_checker",
            attempt=2,
            exit_code=1,
            status="failure",
            error="1 failed",
        ),
        StepRunInput(
            stage_id="verify",
            runner="docker_checker",
            attempt=2,
            exit_code=0,
            status="success",
            summary="pytest y ruff en verde.",
        ),
    )
    created = [ctx.store.record_step_run(task.task_id, item) for item in records]

    response = client.get(f"/api/tasks/{task.task_id}", headers=_headers())
    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()["step_runs"]}

    assert rows[created[0].id].get("failure_cause") is None
    assert rows[created[1].id].get("failure_cause") == "infrastructure"
    assert rows[created[2].id].get("failure_cause") == "infrastructure"
    assert rows[created[3].id].get("failure_cause") == "checks"
    assert rows[created[4].id].get("failure_cause") is None
    assert [rows[item.id]["attempt"] for item in created] == [1, 1, 1, 2, 2]
    assert [rows[item.id]["exit_code"] for item in created] == [1, 127, -1, 1, 0]


def test_task_detail_leaves_audit_unknown_runner_and_incomplete_records_without_cause(
    tmp_path: Path,
) -> None:
    ctx, client, repo_path, _runner = _build_context(tmp_path)
    task = ctx.store.create_task(
        task_id="task-causes-2",
        repo_path=str(repo_path),
        title="Registros sin causa nueva",
        workflow_name="sdd",
    )
    records = (
        # An audit quoting infrastructure words or 127 is still not a command check.
        StepRunInput(
            stage_id="code_audit",
            role="auditor",
            runner="opencode",
            model="m1",
            attempt=1,
            exit_code=127,
            status="failure",
            error="exit 127 connection refused",
        ),
        StepRunInput(
            stage_id="check",
            runner="unknown_checker",
            attempt=1,
            exit_code=127,
            status="failure",
            error="exit 127",
        ),
        StepRunInput(
            stage_id="verify",
            runner="subprocess_checker",
            attempt=1,
            exit_code=0,
            status="failure",
            error="exit 127 without exit code",
        ),
        StepRunInput(
            stage_id="check",
            runner=None,
            attempt=1,
            exit_code=1,
            status="failure",
            error="legacy record without runner",
        ),
        StepRunInput(
            stage_id="verify",
            runner="docker_checker",
            attempt=1,
            exit_code=1,
            status="success",
            error="quoted failure text must not classify a success",
        ),
    )
    created = [ctx.store.record_step_run(task.task_id, item) for item in records]

    response = client.get(f"/api/tasks/{task.task_id}", headers=_headers())
    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()["step_runs"]}

    assert [rows[item.id].get("failure_cause") for item in created] == [None] * len(created)
    assert [rows[item.id]["exit_code"] for item in created] == [127, 127, 0, 1, 1]
