"""Web API contract tests for VerificationEvidence.base_red JSON exposure."""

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
    BacklogItemStatus,
    BaseRedReceipt,
    BaseRedStatus,
    CheckEvidenceItem,
    FactoryConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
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


class _StubRunner:
    def __init__(self, name: str) -> None:
        self.name = name

    def run(self, request: RunRequest) -> RunResult:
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


def _build_web_context(
    tmp_path: Path,
) -> tuple[WebAppContext, SqliteTaskStore, Path]:
    repo_path = tmp_path / "repo-alpha"
    _init_git_repo(repo_path)

    state_dir = tmp_path / "state"
    db_path = state_dir / "factory.db"
    events_path = state_dir / "events.jsonl"
    live_logs_dir = state_dir / "live_logs"
    artifacts_root = state_dir / "artifacts"

    cfg = FactoryConfig(
        db_path=db_path,
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="true", e2e_cmd="N/A"),
        roles={
            "spec_writer": RoleRoutingConfig(runner="agy", model="fast"),
            "builder": RoleRoutingConfig(runner="agy", model="fast"),
            "auditor": RoleRoutingConfig(runner="opencode", model="fast"),
            "discovery": RoleRoutingConfig(runner="agy", model="fast"),
        },
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
        artifacts=ArtifactsConfig(root_dir=artifacts_root),
        web=WebConfig(
            host="127.0.0.1",
            port=8787,
            cookie_secure=False,
            static_dir=None,
            events_path=events_path,
            live_logs_dir=live_logs_dir,
            repos={"alpha": repo_path},
        ),
    )

    store = SqliteTaskStore(db_path)
    store.initialize()
    worktree_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    artifact_store = LocalArtifactStore(cfg.artifacts)
    live_sink = JsonlLiveLogSink(live_logs_dir)
    notifier = JsonlFileNotifier(events_path)

    registry = RunnerRegistry()
    registry.register("agy", _StubRunner("agy"))
    registry.register("opencode", _StubRunner("opencode"))

    orchestrator = SddPipelineOrchestrator(
        store=store,
        worktree_manager=worktree_mgr,
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
        workflow_loader=FileWorkflowLoader(),
        artifact_store=artifact_store,
        live_log_sink=live_sink,
    )
    discovery_service = DiscoveryService(
        store=store,
        orchestrator=orchestrator,
        runner_registry=registry,
        worktree_manager=worktree_mgr,
        notifier=notifier,
    )
    ctx = WebAppContext(
        config=cfg,
        config_loader=CascadeConfigLoader(),
        store=store,
        orchestrator=orchestrator,
        discovery_service=discovery_service,
        artifact_store=artifact_store,
        live_log_sink=live_sink,
        workflow_loader=FileWorkflowLoader(),
        worktree_manager=worktree_mgr,
        events_path=events_path,
        auth_token=TEST_TOKEN,
        insecure_dev=False,
    )
    return ctx, store, repo_path


def test_task_detail_exposes_base_red_separately_and_preserves_historical_receipts(
    tmp_path: Path,
) -> None:
    ctx, store, repo_path = _build_web_context(tmp_path)
    app = create_web_app(ctx)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    # Task 1: receipt with Base-Red shadow payload
    store.create_task("task-br-api", str(repo_path), "Base-Red API exposure")
    store.transition_task("task-br-api", TaskStatus.RUNNING, current_stage="verify")
    evidence = VerificationEvidence(
        stage_id="verify",
        checks=(CheckEvidenceItem("pytest -q", True, 0, 0.5),),
        all_checks_passed=True,
        base_red=BaseRedReceipt(
            mode="shadow",
            status=BaseRedStatus.FAIL_THEN_PASS,
            base_ref="abc1234",
            test_files=("tests/test_feature.py",),
            command="pytest -q tests/test_feature.py",
            base_exit_code=1,
            candidate_passed=True,
            duration_sec=0.35,
            reason="Candidate tests failed on base_ref and passed on candidate.",
            error_excerpt="AssertionError: expected 2 == 1",
        ),
    )
    store.save_verification_evidence("task-br-api", serialize_verification_evidence(evidence))
    store.transition_task("task-br-api", TaskStatus.COMPLETED)

    resp = client.get("/api/tasks/task-br-api", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    ev_json = body["verification_evidence"]
    assert ev_json["all_checks_passed"] is True
    assert len(ev_json["checks"]) == 1
    assert ev_json["checks"][0]["command"] == "pytest -q"
    assert ev_json["base_red"] == {
        "mode": "shadow",
        "status": "fail_then_pass",
        "base_ref": "abc1234",
        "test_files": ["tests/test_feature.py"],
        "command": "pytest -q tests/test_feature.py",
        "base_exit_code": 1,
        "candidate_passed": True,
        "duration_sec": 0.35,
        "reason": "Candidate tests failed on base_ref and passed on candidate.",
        "error_excerpt": "AssertionError: expected 2 == 1",
    }

    # Task 2: historical receipt JSON without base_red key
    store.create_task("task-hist-api", str(repo_path), "Historical receipt")
    store.transition_task("task-hist-api", TaskStatus.RUNNING, current_stage="verify")
    hist_payload = json.loads(serialize_verification_evidence(evidence))
    hist_payload.pop("base_red", None)
    store.save_verification_evidence("task-hist-api", json.dumps(hist_payload))
    store.transition_task("task-hist-api", TaskStatus.COMPLETED)

    hist_resp = client.get("/api/tasks/task-hist-api", headers=headers)
    assert hist_resp.status_code == 200
    hist_ev = hist_resp.json()["verification_evidence"]
    assert hist_ev["all_checks_passed"] is True
    assert "base_red" not in hist_ev


def test_web_api_retry_diagnostics_atomic_transition_park_and_backlog_decoupling(
    tmp_path: Path,
) -> None:
    from compass_factory.core.backlog import BacklogService

    ctx, store, repo_path = _build_web_context(tmp_path)
    app = create_web_app(ctx)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    wt = ctx.worktree_manager.create_worktree(repo_path, "task-api-retry")
    (wt.worktree_path / "untracked_api.py").write_text("x = 1\n", encoding="utf-8")

    backlog = BacklogService(store=store, orchestrator=ctx.orchestrator)
    bl_item = backlog.create_item(
        repo_alias="alpha",
        repo_path=repo_path,
        title="Recoverable API Task",
    )
    task = store.create_task(
        "task-api-retry",
        str(repo_path),
        "Recoverable API Task",
        initial_stage="code_audit",
    )
    store.update_backlog_item(
        bl_item.item_id,
        status=BacklogItemStatus.QUEUED,
        task_id=task.task_id,
    )
    store.transition_task(
        task.task_id,
        TaskStatus.RUNNING,
        current_stage="code_audit",
        worktree_path=str(wt.worktree_path),
        branch_name=wt.branch_name,
    )
    store.transition_task(
        task.task_id,
        TaskStatus.FAILED,
        current_stage="code_audit",
        error="VERDICT: REQUEST_CHANGES",
    )

    plan_resp = client.get(f"/api/tasks/{task.task_id}/retry-plan", headers=headers)
    assert plan_resp.status_code == 200
    plan = plan_resp.json()
    assert plan["failure_cause"] == "audit"
    assert plan["recommended_stage"] == "build"
    assert "untracked_api.py" in plan["recoverable_changes"]["untracked_files"]

    bl_resp = client.get(f"/api/backlog/{bl_item.item_id}", headers=headers)
    assert bl_resp.status_code == 200
    bl_payload = bl_resp.json()
    assert bl_payload["item"]["status"] == "QUEUED"
    assert bl_payload["item"]["task_status"] == "FAILED"
    assert bl_payload["linked_task_diagnostics"]["failure_cause"] == "audit"

    bad_resp = client.post(
        f"/api/tasks/{task.task_id}/retry",
        headers=headers,
        json={"target_stage": "nonexistent"},
    )
    assert bad_resp.status_code == 400

    park_resp = client.post(
        f"/api/tasks/{task.task_id}/park",
        headers=headers,
        json={"reason": "Aparcada desde API"},
    )
    assert park_resp.status_code == 200
    assert park_resp.json()["task"]["parked_reason"] == "Aparcada desde API"

    ok_resp = client.post(
        f"/api/tasks/{task.task_id}/retry",
        headers=headers,
        json={
            "target_stage": "build",
            "note": "Fix audit finding",
            "role_overrides": {"builder": {"runner": "agy", "model": "fast"}},
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["task"]["status"] == "QUEUED"
    assert ok_resp.json()["task"]["current_stage"] == "build"

    dup_resp = client.post(
        f"/api/tasks/{task.task_id}/retry",
        headers=headers,
        json={"target_stage": "build"},
    )
    assert dup_resp.status_code == 409
