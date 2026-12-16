"""TDD tests for Spec 30 Corte C: First-class manual resolution FAILED -> COMPLETED."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.notifiers import JsonlFileNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.web_api import WebAppContext, create_web_app
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.cli import app as cli_app
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.fsm import DEFAULT_PIPELINE_STAGES, InvalidStateTransitionError
from compass_factory.core.models import (
    ArtifactsConfig,
    BacklogItemStatus,
    FactoryConfig,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
    WebConfig,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.ports.worktree_manager import WorktreeError

TEST_TOKEN = "test-secret-token-0123456789abcdef"


class _DummyRunner:
    name = "agy"

    def run(self, request: RunRequest) -> RunResult:
        return RunResult(
            status=RunStatus.SUCCESS,
            exit_code=0,
            output="ok",
            runner="agy",
            model=request.model,
        )


def _init_git_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def _make_config(tmp_path: Path, repo: Path) -> FactoryConfig:
    state_dir = tmp_path / "state"
    return FactoryConfig(
        db_path=state_dir / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(test_cmd="true", lint_cmd="true", e2e_cmd="N/A"),
        roles={
            "spec_writer": RoleRoutingConfig("agy", "fast"),
            "builder": RoleRoutingConfig("agy", "fast"),
            "auditor": RoleRoutingConfig("agy", "fast"),
        },
        stages=DEFAULT_PIPELINE_STAGES,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=True, max_diff_lines=400),
        artifacts=ArtifactsConfig(root_dir=state_dir / "artifacts"),
        web=WebConfig(
            host="127.0.0.1",
            port=8787,
            cookie_secure=False,
            events_path=state_dir / "events.jsonl",
            live_logs_dir=state_dir / "live_logs",
            repos={"alpha": repo},
        ),
    )


def _create_failed_task(
    store: SqliteTaskStore,
    wm: GitWorktreeManager,
    repo: Path,
    task_id: str,
    *,
    with_worktree: bool = True,
) -> None:
    wt_path: str | None = None
    branch_name: str | None = None
    if with_worktree:
        wt = wm.create_worktree(repo, task_id)
        wt_path = str(wt.worktree_path)
        branch_name = wt.branch_name
    store.create_task(
        task_id,
        str(repo),
        f"Failed task {task_id}",
        initial_stage="code_audit",
    )
    store.transition_task(
        task_id,
        TaskStatus.RUNNING,
        current_stage="code_audit",
        worktree_path=wt_path,
        branch_name=branch_name,
    )
    store.transition_task(
        task_id,
        TaskStatus.FAILED,
        current_stage="code_audit",
        error="Blocked after max retries",
    )


def test_git_worktree_resolve_commit_ref_validates_and_derives_urls(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    head_sha = _init_git_repo(repo)
    wm = GitWorktreeManager(tmp_path / "wt")

    # Without origin remote -> resolves full SHA, URL is None
    sha, url = wm.resolve_commit_ref(repo, head_sha[:7])
    assert sha == head_sha
    assert url is None

    # Local filesystem remote -> unsupported scheme, URL is None
    subprocess.run(["git", "remote", "add", "origin", "/tmp/local-bare.git"], cwd=repo, check=True)
    sha, url = wm.resolve_commit_ref(repo, "HEAD")
    assert sha == head_sha
    assert url is None

    # HTTPS GitHub remote -> commit URL
    subprocess.run(
        ["git", "remote", "set-url", "origin", "https://github.com/acme/compass-factory.git"],
        cwd=repo,
        check=True,
    )
    sha, url = wm.resolve_commit_ref(repo, head_sha[:10])
    assert sha == head_sha
    assert url == f"https://github.com/acme/compass-factory/commit/{head_sha}"

    # SSH remote -> normalized HTTPS commit URL
    subprocess.run(
        ["git", "remote", "set-url", "origin", "git@github.com:acme/compass-factory.git"],
        cwd=repo,
        check=True,
    )
    sha, url = wm.resolve_commit_ref(repo, head_sha)
    assert sha == head_sha
    assert url == f"https://github.com/acme/compass-factory/commit/{head_sha}"

    # Unknown or empty ref -> WorktreeError
    with pytest.raises(WorktreeError):
        wm.resolve_commit_ref(repo, "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef")
    with pytest.raises(WorktreeError):
        wm.resolve_commit_ref(repo, "   ")


def test_orchestrator_resolve_task_manually_lifecycle_and_pruning(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    head_sha = _init_git_repo(repo)
    subprocess.run(
        ["git", "remote", "add", "origin", "git@github.com:acme/demo.git"],
        cwd=repo,
        check=True,
    )
    cfg = _make_config(tmp_path, repo)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wm = GitWorktreeManager(cfg.worktree_base_dir)
    reg = RunnerRegistry()
    reg.register("agy", _DummyRunner())
    notifier = JsonlFileNotifier(cfg.web.events_path or tmp_path / "events.jsonl")
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wm,
        runner_registry=reg,
        checker=SubprocessChecker(),
        notifier=notifier,
        workflow_loader=FileWorkflowLoader(),
    )

    # 1) Prune worktree=True removes worktree + factory branch + sets derived commit URL
    _create_failed_task(store, wm, repo, "task-res-1", with_worktree=True)
    wt_dir = cfg.worktree_base_dir / "task-res-1"
    assert wt_dir.is_dir()

    resolved = orch.resolve_task_manually(
        "task-res-1",
        commit_ref=head_sha[:8],
        note="Aplicado en local en Spec 29.",
        requested_by="operator",
        config=cfg,
    )
    assert resolved.status is TaskStatus.COMPLETED
    assert resolved.worktree_path is None
    assert resolved.error is None
    assert resolved.pr_url == f"https://github.com/acme/demo/commit/{head_sha}"
    assert not wt_dir.exists()
    branches = subprocess.run(
        ["git", "branch", "--list", "factory/task-res-1"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert branches == ""

    steps = store.list_step_runs("task-res-1")
    assert steps[-1].runner == "human_governance"
    assert steps[-1].status == "resolved_manually"
    assert "Aplicado en local en Spec 29." in (steps[-1].summary or "")
    assert head_sha in (steps[-1].summary or "")

    # 2) Rejects COMPLETED task
    with pytest.raises(InvalidStateTransitionError):
        orch.resolve_task_manually("task-res-1", commit_ref=head_sha, config=cfg)

    # 3) prune_worktree=False + explicit pr_url + preserves worktree
    _create_failed_task(store, wm, repo, "task-res-2", with_worktree=True)
    wt_dir_2 = cfg.worktree_base_dir / "task-res-2"
    kept = orch.resolve_task_manually(
        "task-res-2",
        commit_ref=head_sha,
        pr_url="https://github.com/acme/demo/pull/42",
        prune_worktree=False,
        config=cfg,
    )
    assert kept.status is TaskStatus.COMPLETED
    assert kept.worktree_path == str(wt_dir_2.resolve())
    assert wt_dir_2.is_dir()
    assert kept.pr_url == "https://github.com/acme/demo/pull/42"

    # 4) Rejects RUNNING task and invalid commit SHA
    store.create_task("task-run-1", str(repo), "Running", initial_stage="build")
    store.transition_task("task-run-1", TaskStatus.RUNNING, current_stage="build")
    with pytest.raises(InvalidStateTransitionError):
        orch.resolve_task_manually("task-run-1", commit_ref=head_sha, config=cfg)

    # Rejects unsafe non-http(s) pr_url scheme
    _create_failed_task(store, wm, repo, "task-res-badurl", with_worktree=False)
    with pytest.raises(ValueError, match="http"):
        orch.resolve_task_manually(
            "task-res-badurl",
            commit_ref=head_sha,
            pr_url="javascript:alert(1)",
            config=cfg,
        )

    _create_failed_task(store, wm, repo, "task-res-badsha", with_worktree=False)
    with pytest.raises(WorktreeError):
        orch.resolve_task_manually("task-res-badsha", commit_ref="nonexistent999", config=cfg)


def test_cli_resolve_command_transitions_task_and_syncs_backlog(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    head_sha = _init_git_repo(repo)
    cfg = _make_config(tmp_path, repo)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wm = GitWorktreeManager(cfg.worktree_base_dir)
    _create_failed_task(store, wm, repo, "task-cli-res", with_worktree=True)
    store.create_backlog_item(
        "bl-cli-res",
        "alpha",
        str(repo),
        "Rescatar desde CLI",
        status=BacklogItemStatus.QUEUED,
        task_id="task-cli-res",
    )

    runner = CliRunner()
    res = runner.invoke(
        cli_app,
        [
            "resolve",
            "task-cli-res",
            "--commit",
            head_sha[:8],
            "--note",
            "Cerrado por CLI",
            "--repo",
            str(repo),
            "--db",
            str(cfg.db_path),
            "--json",
        ],
    )
    assert res.exit_code == 0, res.stderr
    data = json.loads(res.stdout)
    assert data["status"] == "COMPLETED"
    assert any(step["status"] == "resolved_manually" for step in data["steps"])

    synced_item = store.get_backlog_item("bl-cli-res")
    assert synced_item is not None
    assert synced_item.status is BacklogItemStatus.DONE


def test_rest_resolve_endpoint_and_unconditional_backlog_sync(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    head_sha = _init_git_repo(repo)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://github.com/acme/demo.git"],
        cwd=repo,
        check=True,
    )
    cfg = _make_config(tmp_path, repo)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wm = GitWorktreeManager(cfg.worktree_base_dir)
    _create_failed_task(store, wm, repo, "task-web-res", with_worktree=True)
    store.create_backlog_item(
        "bl-web-res",
        "alpha",
        str(repo),
        "Sincronizar incluso con backlog_service=None",
        status=BacklogItemStatus.QUEUED,
        task_id="task-web-res",
    )

    reg = RunnerRegistry()
    reg.register("agy", _DummyRunner())
    events_path = cfg.web.events_path or tmp_path / "events.jsonl"
    notifier = JsonlFileNotifier(events_path)
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=wm,
        runner_registry=reg,
        checker=SubprocessChecker(),
        notifier=notifier,
        workflow_loader=FileWorkflowLoader(),
    )
    discovery = DiscoveryService(store=store, orchestrator=orch, runner_registry=reg)
    ctx = WebAppContext(
        config=cfg,
        config_loader=CascadeConfigLoader(),
        store=store,
        orchestrator=orch,
        discovery_service=discovery,
        backlog_service=None,
        artifact_store=LocalArtifactStore(cfg.artifacts),
        live_log_sink=JsonlLiveLogSink(cfg.web.live_logs_dir or tmp_path / "live"),
        workflow_loader=FileWorkflowLoader(),
        worktree_manager=wm,
        events_path=events_path,
        auth_token=TEST_TOKEN,
    )
    client = TestClient(create_web_app(ctx))
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    # Bad commit or invalid pr_url scheme -> 400
    bad_resp = client.post(
        "/api/tasks/task-web-res/resolve",
        headers=headers,
        json={"commit_ref": "badcommit000"},
    )
    assert bad_resp.status_code == 400

    bad_url_resp = client.post(
        "/api/tasks/task-web-res/resolve",
        headers=headers,
        json={"commit_ref": head_sha, "pr_url": "ftp://example.com/1"},
    )
    assert bad_url_resp.status_code == 400

    # Valid resolve -> 200 + COMPLETED + backlog item DONE
    ok_resp = client.post(
        "/api/tasks/task-web-res/resolve",
        headers=headers,
        json={
            "commit_ref": head_sha[:10],
            "note": "Resuelto desde kband.",
            "prune_worktree": True,
        },
    )
    assert ok_resp.status_code == 200, ok_resp.text
    payload = ok_resp.json()
    assert payload["task"]["status"] == "COMPLETED"
    assert payload["task"]["pr_url"] == f"https://github.com/acme/demo/commit/{head_sha}"
    assert any(s["status"] == "resolved_manually" for s in payload["step_runs"])

    synced_item = store.get_backlog_item("bl-web-res")
    assert synced_item is not None
    assert synced_item.status is BacklogItemStatus.DONE

    # Repeat on COMPLETED task -> 409 Conflict
    conflict_resp = client.post(
        "/api/tasks/task-web-res/resolve",
        headers=headers,
        json={"commit_ref": head_sha},
    )
    assert conflict_resp.status_code == 409
