"""Tests for Spec 26: PR merge upon explicit human approval and eager backlog sync."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from order_contract_support import confirmed
from rich.text import Text
from typer.testing import CliRunner

from compass_factory.adapters.config_loader import (
    CascadeConfigLoader,
    ConfigLoadError,
    load_factory_config,
)
from compass_factory.adapters.docker_checker import DockerChecker
from compass_factory.adapters.docker_runner import (
    SECRET_ENV_DENYLIST,
    DockerAgentRunner,
    is_forbidden_mount_path,
)
from compass_factory.adapters.gh_pr_delivery import GhPrDelivery
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.notifiers import TelegramNotifier
from compass_factory.adapters.runner_common import execute_subprocess, run_cli_command
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.cli import app as cli_app
from compass_factory.core.backlog import BacklogService
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.merge_governance import (
    evaluate_merge_governance,
    normalize_repo_remote,
)
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemStatus,
    BacklogPriority,
    DeliveryConfig,
    DockerMountSpec,
    DockerRunnerConfig,
    FactoryConfig,
    GitSyncConfig,
    GovernanceConfig,
    MergeAuthorization,
    MergeAuthorizationError,
    NotificationEvent,
    PrDeliveryResult,
    RepoIdentity,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StepRunInput,
    TaskStatus,
    TelegramInlineButton,
    TelegramUpdate,
    VerificationCommands,
    VerifyDockerConfig,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.telegram_bot import TelegramBotService
from compass_factory.ports.pr_delivery import PrDeliveryError


class _RecordingNotifier:
    def __init__(self) -> None:
        self.events: list[NotificationEvent] = []

    def notify(self, event: NotificationEvent) -> None:
        self.events.append(event)


class _RecordingPrDelivery:
    def __init__(
        self,
        *,
        action: str = "pr_merged",
        merged: bool = True,
        pr_url: str = "https://example.invalid/org/repo/pull/99",
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self._action = action
        self._merged = merged
        self._pr_url = pr_url

    def deliver_pr(
        self,
        *,
        worktree_path: Path,
        branch_name: str,
        title: str,
        body: str,
        delivery_config: DeliveryConfig,
        draft: bool,
        auto_merge: bool,
        existing_pr_url: str | None = None,
        merge_authorization: MergeAuthorization | None = None,
        require_explicit_merge_authorization: bool = False,
        **_governance: object,
    ) -> PrDeliveryResult:
        self.calls.append(
            {
                "worktree_path": worktree_path,
                "branch_name": branch_name,
                "title": title,
                "draft": draft,
                "auto_merge": auto_merge,
                "existing_pr_url": existing_pr_url,
                "merge_authorization": merge_authorization,
                "require_explicit_merge_authorization": require_explicit_merge_authorization,
            }
        )
        return PrDeliveryResult(
            branch_name=branch_name,
            pr_url=existing_pr_url or self._pr_url,
            draft=draft,
            merged=(auto_merge and not draft and self._merged),
            action=(self._action if (auto_merge and not draft) else "pr_ready"),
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
    (repo_path / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    (repo_path / "app.py").write_text("def ok() -> bool:\n    return True\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"], cwd=repo_path, check=True, capture_output=True
    )


def _make_config(
    tmp_path: Path,
    repo_path: Path,
    *,
    merge_on_human_approval: bool = False,
) -> FactoryConfig:
    worktrees = tmp_path / "worktrees"
    worktrees.mkdir(parents=True, exist_ok=True)
    base = load_factory_config(repo_path=repo_path)
    wf_profile = FileWorkflowLoader().load("sdd", repo_path=repo_path)
    stages = tuple(
        replace(stage, commands=("test_cmd",)) if stage.id == "check" else stage
        for stage in wf_profile.stages
    )
    return replace(
        base,
        db_path=tmp_path / "factory.db",
        worktree_base_dir=worktrees,
        workflow="sdd",
        stages=stages,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="python3 -c 'import app; assert app.ok()'",
            lint_cmd="python3 -c 'assert True'",
            e2e_cmd="N/A",
        ),
        roles={
            "discovery": RoleRoutingConfig(runner="stub", model="m1"),
            "spec_writer": RoleRoutingConfig(runner="stub", model="m1"),
            "builder": RoleRoutingConfig(runner="stub", model="m1"),
            "auditor": RoleRoutingConfig(runner="stub", model="m1"),
        },
        # Force HIGH_RISK on protected_paths so risk_gate pauses in AWAITING_APPROVAL
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=False, protected_paths=("app.py",)),
        delivery=DeliveryConfig(
            enabled=True,
            remote="origin",
            base_branch="main",
            draft_on_high_risk=True,
            merge_method="squash",
            delete_branch_on_merge=True,
            merge_on_human_approval=merge_on_human_approval,
        ),
        git_sync=replace(
            base.git_sync,
            merge_before_push=False,
            fetch_before_worktree=False,
        ),
    )


def test_delivery_config_merge_on_human_approval_default_and_cascade(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    default_cfg = load_factory_config(repo_path=repo)
    assert default_cfg.delivery.merge_on_human_approval is False

    global_cfg = tmp_path / "global.yaml"
    global_cfg.write_text("delivery:\n  enabled: true\n  merge_on_human_approval: true\n")
    (repo / "factory.yaml").write_text("delivery:\n  merge_method: merge\n")
    inherited = load_factory_config(repo_path=repo, global_config_path=global_cfg)
    assert inherited.delivery.merge_on_human_approval is True
    assert inherited.delivery.merge_method == "merge"

    (repo / "factory.yaml").write_text("delivery:\n  merge_on_human_approval: false\n")
    overridden = load_factory_config(repo_path=repo, global_config_path=global_cfg)
    assert overridden.delivery.merge_on_human_approval is False


def test_gh_pr_delivery_auto_merge_fallback_and_real_error_propagation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cmds: list[list[str]] = []

    def fake_run_fallback(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmds.append(cmd)
        if cmd[:3] == ["git", "-C", str(tmp_path)]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout='{"url": "https://github.com/org/repo/pull/5", "isDraft": true}',
                stderr="",
            )
        if cmd[:3] == ["gh", "pr", "ready"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["gh", "pr", "merge"]:
            if "--auto" not in cmd:
                return subprocess.CompletedProcess(
                    cmd,
                    1,
                    stdout="",
                    stderr="Pull request is not mergeable: required status check 'test' pending",
                )
            return subprocess.CompletedProcess(cmd, 0, stdout="auto-merge enabled", stderr="")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    monkeypatch.setattr(subprocess, "run", fake_run_fallback)
    delivery = GhPrDelivery()
    res = delivery.deliver_pr(
        worktree_path=tmp_path,
        branch_name="factory/task-5",
        title="Task 5",
        body="Body",
        delivery_config=DeliveryConfig(
            enabled=True,
            merge_method="squash",
            delete_branch_on_merge=True,
        ),
        draft=False,
        auto_merge=True,
        existing_pr_url="https://github.com/org/repo/pull/5",
    )
    assert res == PrDeliveryResult(
        branch_name="factory/task-5",
        pr_url="https://github.com/org/repo/pull/5",
        draft=False,
        merged=False,
        action="pr_auto_merge_enabled",
    )
    assert [
        "gh",
        "pr",
        "merge",
        "https://github.com/org/repo/pull/5",
        "--auto",
        "--squash",
        "--delete-branch",
    ] in cmds

    # Real merge conflict must raise PrDeliveryError without falling back, even if "not mergeable".
    conflict_cmds: list[list[str]] = []

    def fake_run_conflict(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        conflict_cmds.append(list(cmd))
        if cmd[:3] == ["gh", "pr", "merge"] and "--auto" not in cmd:
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr="Pull request is not mergeable: merge conflicts and cannot be merged.",
            )
        return fake_run_fallback(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run_conflict)
    with pytest.raises(PrDeliveryError, match="merge conflicts"):
        delivery.deliver_pr(
            worktree_path=tmp_path,
            branch_name="factory/task-5",
            title="Task 5",
            body="Body",
            delivery_config=DeliveryConfig(enabled=True),
            draft=False,
            auto_merge=True,
            existing_pr_url="https://github.com/org/repo/pull/5",
        )
    assert not any("--auto" in cmd for cmd in conflict_cmds)

    # Failure inside the --auto fallback itself also propagates as PrDeliveryError.
    def fake_run_auto_fails(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["gh", "pr", "merge"] and "--auto" in cmd:
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="Auto-merge is not allowed on this repository."
            )
        if cmd[:3] == ["gh", "pr", "merge"]:
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="GraphQL: required status check expected."
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run_auto_fails)
    with pytest.raises(PrDeliveryError, match="Auto-merge is not allowed"):
        delivery.deliver_pr(
            worktree_path=tmp_path,
            branch_name="factory/task-5",
            title="Task 5",
            body="Body",
            delivery_config=DeliveryConfig(enabled=True),
            draft=False,
            auto_merge=True,
            existing_pr_url="https://github.com/org/repo/pull/5",
        )


def test_approve_task_merge_override_config_intermediate_pause_and_backlog_sync(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    _set_git_remote(repo, "https://example.invalid/org/repo.git")

    class _StubRunner:
        name = "stub"

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: spec\n" in req.prompt:
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                (req.workspace_dir / "app.py").write_text(
                    "def ok() -> bool:\n    return True\n# touched\n", encoding="utf-8"
                )
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built.")
            if "Stage: code_audit\n" in req.prompt:
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    # Case 1: pause_after_spec even with merge=True must NOT trigger PR delivery or merge
    cfg_default = _make_config(tmp_path / "c1", repo, merge_on_human_approval=False)
    store1 = SqliteTaskStore(cfg_default.db_path)
    store1.initialize()
    reg1 = RunnerRegistry()
    reg1.register("stub", _StubRunner())
    pr1 = _RecordingPrDelivery(action="pr_merged", merged=True)
    notif1 = _RecordingNotifier()
    orch1 = SddPipelineOrchestrator(
        store=store1,
        runner_registry=reg1,
        worktree_manager=GitWorktreeManager(cfg_default.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        notifier=notif1,
        pr_delivery=pr1,
    )
    backlog1 = BacklogService(store=store1, orchestrator=orch1)
    item1 = backlog1.create_item(
        repo_alias="demo",
        repo_path=repo,
        title="Item with spec pause",
        kind=BacklogItemKind.FEATURE,
        priority=BacklogPriority.P1,
    )
    _upd1, task1 = backlog1.launch_item(
        item1.item_id,
        config=cfg_default,
        pause_after_spec=True,
    )
    paused_spec = orch1.run_task(task1.task_id, repo, cfg_default, auto_commit=True)
    assert paused_spec.status is TaskStatus.AWAITING_APPROVAL
    assert paused_spec.current_stage == "spec"

    approved_spec = orch1.approve_task(task1.task_id, merge=True, config=cfg_default)
    assert approved_spec.status is TaskStatus.QUEUED
    assert approved_spec.current_stage == "build"
    assert pr1.calls == []  # Never delivered/merged on intermediate checkpoint!

    # Reach final risk_gate (HIGH_RISK draft PR created with auto_merge=False)
    paused_gate = orch1.run_task(task1.task_id, repo, cfg_default, auto_commit=True)
    assert paused_gate.status is TaskStatus.AWAITING_APPROVAL
    assert paused_gate.current_stage == "risk_gate"
    assert pr1.calls[-1]["draft"] is True
    assert pr1.calls[-1]["auto_merge"] is False

    # Explicit approve(merge=True) triggers merge + records pr_merged + sync_task_status -> DONE
    completed1 = orch1.approve_task(task1.task_id, note="Ship it", merge=True, config=cfg_default)
    assert completed1.status is TaskStatus.COMPLETED
    assert pr1.calls[-1]["draft"] is False
    assert pr1.calls[-1]["auto_merge"] is True
    delivery_steps = [s for s in store1.list_step_runs(task1.task_id) if s.runner == "pr_delivery"]
    assert "pr_merged:" in (delivery_steps[-1].summary or "")
    assert "pr_merged" in notif1.events[-1].message

    synced_item = backlog1.sync_task_status(completed1.task_id)
    assert synced_item is not None
    assert synced_item.status is BacklogItemStatus.DONE

    # Case 2: merge_on_human_approval=True by default, overridden by explicit merge=False
    cfg_auto = _make_config(tmp_path / "c2", repo, merge_on_human_approval=True)
    store2 = SqliteTaskStore(cfg_auto.db_path)
    store2.initialize()
    reg2 = RunnerRegistry()
    reg2.register("stub", _StubRunner())
    pr2 = _RecordingPrDelivery()
    orch2 = SddPipelineOrchestrator(
        store=store2,
        runner_registry=reg2,
        worktree_manager=GitWorktreeManager(cfg_auto.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr2,
    )
    t2 = orch2.enqueue_task(repo, "Respect explicit merge=False", cfg_auto)
    p2 = orch2.run_task(t2.task_id, repo, cfg_auto, auto_commit=True)
    assert p2.status is TaskStatus.AWAITING_APPROVAL
    c2 = orch2.approve_task(t2.task_id, merge=False, config=cfg_auto)
    assert c2.status is TaskStatus.COMPLETED
    assert pr2.calls[-1]["auto_merge"] is False
    delivery_steps2 = [s for s in store2.list_step_runs(t2.task_id) if s.runner == "pr_delivery"]
    assert "pr_ready:" in (delivery_steps2[-1].summary or "")

    # Case 3: PrDeliveryError during approve_task(..., merge=True) preserves AWAITING_APPROVAL
    class _FailingMergeDelivery:
        def deliver_pr(self, *, draft: bool, **_kwargs: Any) -> PrDeliveryResult:
            if not draft:
                raise PrDeliveryError("Merge conflict on final merge.")
            return PrDeliveryResult(
                branch_name="factory/t3",
                pr_url="https://example.invalid/org/repo/pull/3",
                draft=True,
                merged=False,
                action="draft_created",
            )

    cfg_fail = _make_config(tmp_path / "c3", repo, merge_on_human_approval=False)
    store3 = SqliteTaskStore(cfg_fail.db_path)
    store3.initialize()
    reg3 = RunnerRegistry()
    reg3.register("stub", _StubRunner())
    orch3 = SddPipelineOrchestrator(
        store=store3,
        runner_registry=reg3,
        worktree_manager=GitWorktreeManager(cfg_fail.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=_FailingMergeDelivery(),
    )
    backlog3 = BacklogService(store=store3, orchestrator=orch3)
    item3 = backlog3.create_item(
        repo_alias="demo",
        repo_path=repo,
        title="Propagate merge error",
        kind=BacklogItemKind.FEATURE,
        priority=BacklogPriority.P1,
    )
    _u3, t3 = backlog3.launch_item(item3.item_id, config=cfg_fail)
    p3 = orch3.run_task(t3.task_id, repo, cfg_fail, auto_commit=True)
    assert p3.status is TaskStatus.AWAITING_APPROVAL
    with pytest.raises(PrDeliveryError, match="Merge conflict"):
        orch3.approve_task(t3.task_id, merge=True, config=cfg_fail)
    persisted3 = store3.get_task(t3.task_id)
    assert persisted3 is not None
    assert persisted3.status is TaskStatus.AWAITING_APPROVAL
    failed_delivery = [
        s for s in store3.list_step_runs(t3.task_id) if s.runner == "pr_delivery"
    ][-1]
    assert failed_delivery.status == "failure"
    assert store3.get_backlog_item(item3.item_id).status is BacklogItemStatus.QUEUED


class _FakeTelegramClient:
    def __init__(self, batches: list[list[TelegramUpdate]] | None = None) -> None:
        self.batches = list(batches or [])
        self.sent_messages: list[dict[str, Any]] = []
        self.callback_answers: list[dict[str, Any]] = []

    def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout_sec: int = 20,
    ) -> list[TelegramUpdate]:
        _ = (offset, timeout_sec)
        if not self.batches:
            return []
        return self.batches.pop(0)

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        inline_keyboard: tuple[tuple[TelegramInlineButton, ...], ...] = (),
    ) -> int:
        self.sent_messages.append(
            {"chat_id": chat_id, "text": text, "inline_keyboard": inline_keyboard}
        )
        return len(self.sent_messages)

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        self.callback_answers.append({"callback_query_id": callback_query_id, "text": text})


def _prepare_awaiting_risk_gate_task(
    tmp_path: Path,
    *,
    merge_on_human_approval: bool = False,
) -> tuple[
    Path,
    FactoryConfig,
    SqliteTaskStore,
    SddPipelineOrchestrator,
    BacklogService,
    _RecordingPrDelivery,
    str,
    str,
]:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    _set_git_remote(repo, "https://example.invalid/org/repo.git")
    cfg = _make_config(tmp_path, repo, merge_on_human_approval=merge_on_human_approval)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    class _StubRunner:
        name = "stub"

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: spec\n" in req.prompt:
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                (req.workspace_dir / "app.py").write_text(
                    "def ok() -> bool:\n    return True\n# chg\n", encoding="utf-8"
                )
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Built.")
            if "Stage: code_audit\n" in req.prompt:
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    reg = RunnerRegistry()
    reg.register("stub", _StubRunner())
    pr_delivery = _RecordingPrDelivery(action="pr_merged", merged=True)
    orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=reg,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr_delivery,
    )
    backlog = BacklogService(store=store, orchestrator=orch)
    item = backlog.create_item(
        repo_alias="demo",
        repo_path=repo,
        title="Merge test task",
        kind=BacklogItemKind.FEATURE,
        priority=BacklogPriority.P1,
    )
    _u, task = backlog.launch_item(item.item_id, config=cfg)
    paused = orch.run_task(task.task_id, repo, cfg, auto_commit=True)
    assert paused.status is TaskStatus.AWAITING_APPROVAL
    return repo, cfg, store, orch, backlog, pr_delivery, task.task_id, item.item_id


def _write_global_delivery_yaml(
    path: Path, cfg: FactoryConfig, *, merge_on_human_approval: bool
) -> Path:
    path.write_text(
        f"""
worktree_base_dir: {cfg.worktree_base_dir}
db_path: {cfg.db_path}
delivery:
  enabled: true
  base_branch: main
  merge_on_human_approval: {str(merge_on_human_approval).lower()}
git_sync:
  merge_before_push: false
  fetch_before_worktree: false
""",
        encoding="utf-8",
    )
    return path


def test_cli_approve_merge_and_no_merge_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, cfg, store, _orch, _backlog, pr_delivery, task_id, item_id = (
        _prepare_awaiting_risk_gate_task(tmp_path / "cli_merge")
    )
    global_cfg = _write_global_delivery_yaml(
        tmp_path / "global_cli.yaml", cfg, merge_on_human_approval=False
    )
    monkeypatch.setattr(
        "compass_factory.cli._build_orchestrator",
        lambda *_args, **_kwargs: (store, _orch),
    )

    runner = CliRunner()
    result = runner.invoke(
        cli_app,
        [
            "approve",
            task_id,
            "--repo",
            str(repo),
            "--global-config",
            str(global_cfg),
            "--merge",
            "--note",
            "CLI merge",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["status"] == "COMPLETED"
    assert pr_delivery.calls[-1]["auto_merge"] is True
    assert store.get_backlog_item(item_id).status is BacklogItemStatus.DONE

    # Case 2: --no-merge overrides merge_on_human_approval=True
    repo2, cfg2, store2, orch2, _b2, pr2, task_id2, _item2 = _prepare_awaiting_risk_gate_task(
        tmp_path / "cli_no_merge", merge_on_human_approval=True
    )
    global_cfg2 = _write_global_delivery_yaml(
        tmp_path / "global_cli_no_merge.yaml", cfg2, merge_on_human_approval=True
    )
    monkeypatch.setattr(
        "compass_factory.cli._build_orchestrator",
        lambda *_args, **_kwargs: (store2, orch2),
    )
    result2 = runner.invoke(
        cli_app,
        [
            "approve",
            task_id2,
            "--repo",
            str(repo2),
            "--global-config",
            str(global_cfg2),
            "--no-merge",
            "--json",
        ],
    )
    assert result2.exit_code == 0, result2.output
    assert json.loads(result2.output)["status"] == "COMPLETED"
    assert pr2.calls[-1]["auto_merge"] is False


def test_web_api_approve_merge_override_and_backlog_sync(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from compass_factory.adapters.web_api import WebAppContext, create_web_app

    repo, cfg, store, orch, _backlog, pr_delivery, task_id, item_id = (
        _prepare_awaiting_risk_gate_task(tmp_path / "api_merge", merge_on_human_approval=False)
    )
    global_cfg1 = _write_global_delivery_yaml(
        tmp_path / "global_api_1.yaml", cfg, merge_on_human_approval=False
    )
    app = create_web_app(
        WebAppContext(
            config=cfg,
            config_loader=CascadeConfigLoader(),
            store=store,
            orchestrator=orch,
            discovery_service=DiscoveryService(
                store=store,
                orchestrator=orch,
                runner_registry=RunnerRegistry(),
                worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
            ),
            artifact_store=LocalArtifactStore(cfg.artifacts),
            live_log_sink=JsonlLiveLogSink(tmp_path / "logs"),
            workflow_loader=FileWorkflowLoader(),
            worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
            events_path=tmp_path / "events.jsonl",
            global_config_path=global_cfg1,
            insecure_dev=True,
            backlog_service=None,
        )
    )
    client = TestClient(app)

    resp = client.post(
        f"/api/tasks/{task_id}/approve",
        json={"note": "Ship via PWA", "merge": True},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["task"]["status"] == "COMPLETED"
    assert pr_delivery.calls[-1]["auto_merge"] is True
    assert store.get_backlog_item(item_id).status is BacklogItemStatus.DONE

    # Case 2: default merge=None obeys config merge_on_human_approval=True unless merge=False
    repo2, cfg2, store2, orch2, backlog2, pr2, task_id2, _item2 = (
        _prepare_awaiting_risk_gate_task(tmp_path / "api_no_merge", merge_on_human_approval=True)
    )
    global_cfg2 = _write_global_delivery_yaml(
        tmp_path / "global_api_2.yaml", cfg2, merge_on_human_approval=True
    )
    client2 = TestClient(
        create_web_app(
            WebAppContext(
                config=cfg2,
                config_loader=CascadeConfigLoader(),
                store=store2,
                orchestrator=orch2,
                discovery_service=DiscoveryService(
                    store=store2,
                    orchestrator=orch2,
                    runner_registry=RunnerRegistry(),
                    worktree_manager=GitWorktreeManager(cfg2.worktree_base_dir),
                ),
                artifact_store=LocalArtifactStore(cfg2.artifacts),
                live_log_sink=JsonlLiveLogSink(tmp_path / "logs2"),
                workflow_loader=FileWorkflowLoader(),
                worktree_manager=GitWorktreeManager(cfg2.worktree_base_dir),
                events_path=tmp_path / "events2.jsonl",
                global_config_path=global_cfg2,
                insecure_dev=True,
                backlog_service=backlog2,
            )
        )
    )
    resp2 = client2.post(f"/api/tasks/{task_id2}/approve", json={"merge": False})
    assert resp2.status_code == 200
    assert pr2.calls[-1]["auto_merge"] is False


def test_telegram_notifier_and_bot_approve_merge_actions(tmp_path: Path) -> None:
    client = _FakeTelegramClient()
    notifier = TelegramNotifier(client=client, chat_ids=[77])

    # PR awaiting approval includes second row with approve_merge: and approve_only:
    pr_event = NotificationEvent(
        event_type="task_awaiting_approval",
        task_id="task-pr-1",
        repo_path="/tmp/repo",
        title="Ready PR",
        status=TaskStatus.AWAITING_APPROVAL,
        stage_id="risk_gate",
        total_cost_usd=0.02,
        message="HIGH_RISK",
        created_at="2026-12-15T00:00:00+00:00",
        pr_url="https://github.com/org/repo/pull/10",
    )
    notifier.notify(pr_event)
    kb = client.sent_messages[0]["inline_keyboard"]
    assert [btn.callback_data for btn in kb[0]] == [
        "approve:task-pr-1",
        "feedback:task-pr-1",
        "cancel:task-pr-1",
    ]
    assert len(kb) == 2
    assert [btn.callback_data for btn in kb[1]] == [
        "approve_merge:task-pr-1",
        "approve_only:task-pr-1",
    ]

    # Callback approve_merge: merges & syncs backlog; /approve --merge & approve_only work cleanly
    _r1, cfg1, store1, orch1, _b1, pr1, t1_id, i1_id = _prepare_awaiting_risk_gate_task(
        tmp_path / "tg1", merge_on_human_approval=False
    )
    bot_client = _FakeTelegramClient(
        batches=[
            [
                TelegramUpdate(
                    update_id=1,
                    chat_id=77,
                    callback_query_id="cb-1",
                    callback_data=f"approve_merge:{t1_id}",
                )
            ]
        ]
    )
    bot = TelegramBotService(
        client=bot_client,
        store=store1,
        orchestrator=orch1,
        config_resolver=lambda _p: cfg1,
        allowed_chat_ids=[77],
    )
    bot.poll_once()
    assert pr1.calls[-1]["auto_merge"] is True
    assert "pr_merged" in bot_client.sent_messages[-1]["text"]
    assert store1.get_backlog_item(i1_id).status is BacklogItemStatus.DONE

    # Command /approve <id> --merge note and /approve_merge <id> note
    _r2, cfg2, store2, orch2, _b2, pr2, t2_id, _i2_id = _prepare_awaiting_risk_gate_task(
        tmp_path / "tg2", merge_on_human_approval=False
    )
    bot_client2 = _FakeTelegramClient(
        batches=[[TelegramUpdate(update_id=2, chat_id=77, text=f"/approve {t2_id} --merge listo")]]
    )
    bot2 = TelegramBotService(
        client=bot_client2,
        store=store2,
        orchestrator=orch2,
        config_resolver=lambda _p: cfg2,
        allowed_chat_ids=[77],
    )
    bot2.poll_once()
    assert pr2.calls[-1]["auto_merge"] is True
    assert "pr_merged" in bot_client2.sent_messages[-1]["text"]
    human_runs = [s for s in store2.list_step_runs(t2_id) if s.runner == "human_governance"]
    assert human_runs[-1].summary == "listo"

    # Callback approve_only: disables merge even when merge_on_human_approval=True
    _r3, cfg3, store3, orch3, _b3, pr3, t3_id, _i3_id = _prepare_awaiting_risk_gate_task(
        tmp_path / "tg3", merge_on_human_approval=True
    )
    bot_client3 = _FakeTelegramClient(
        batches=[
            [
                TelegramUpdate(
                    update_id=3,
                    chat_id=77,
                    callback_query_id="cb-3",
                    callback_data=f"approve_only:{t3_id}",
                )
            ]
        ]
    )
    bot3 = TelegramBotService(
        client=bot_client3,
        store=store3,
        orchestrator=orch3,
        config_resolver=lambda _p: cfg3,
        allowed_chat_ids=[77],
    )
    bot3.poll_once()
    assert pr3.calls[-1]["auto_merge"] is False

    # Command /approve_merge, /approve --no-merge, /help, and no stale Delivery on intermediate step
    _r4, cfg4, store4, orch4, _b4, pr4, t4_id, i4_id = _prepare_awaiting_risk_gate_task(
        tmp_path / "tg4", merge_on_human_approval=True
    )
    bot_client4 = _FakeTelegramClient(
        batches=[
            [TelegramUpdate(update_id=4, chat_id=77, text="/help")],
            [TelegramUpdate(update_id=5, chat_id=77, text=f"/approve_merge {t4_id} ship it")],
        ]
    )
    bot4 = TelegramBotService(
        client=bot_client4,
        store=store4,
        orchestrator=orch4,
        config_resolver=lambda _p: cfg4,
        allowed_chat_ids=[77],
    )
    assert bot4.poll_once().commands_executed == 1
    assert "/approve_merge" in bot_client4.sent_messages[-1]["text"]
    assert bot4.poll_once().commands_executed == 1
    assert pr4.calls[-1]["auto_merge"] is True
    assert store4.get_backlog_item(i4_id).status is BacklogItemStatus.DONE

    _r5, cfg5, store5, orch5, _b5, pr5, t5_id, _i5_id = _prepare_awaiting_risk_gate_task(
        tmp_path / "tg5", merge_on_human_approval=True
    )
    bot_client5 = _FakeTelegramClient(
        batches=[
            [TelegramUpdate(update_id=6, chat_id=77, text=f"/approve {t5_id} --no-merge hold")]
        ]
    )
    bot5 = TelegramBotService(
        client=bot_client5,
        store=store5,
        orchestrator=orch5,
        config_resolver=lambda _p: cfg5,
        allowed_chat_ids=[77],
    )
    bot5.poll_once()
    assert pr5.calls[-1]["auto_merge"] is False

    # Intermediate approval must not echo stale pr_delivery summary from an earlier stage
    _r6, cfg6, store6, orch6, _b6, _pr6, t6_id, _i6_id = _prepare_awaiting_risk_gate_task(
        tmp_path / "tg6", merge_on_human_approval=False
    )
    store6.record_step_run(
        t6_id,
        StepRunInput(
            stage_id="risk_gate",
            runner="pr_delivery",
            status="success",
            summary="draft_created:https://example.invalid/pr/99",
        ),
    )
    reopened = orch6.feedback_task(t6_id, "Reopen at build", target_stage="build", config=cfg6)
    assert reopened.status is TaskStatus.QUEUED

    cfg6_paused = replace(
        cfg6,
        stages=tuple(
            replace(s, require_approval=True) if s.id == "build" else s for s in cfg6.stages
        ),
    )
    paused_mid = orch6.run_task(t6_id, _r6, cfg6_paused, auto_commit=True)
    assert paused_mid.status is TaskStatus.AWAITING_APPROVAL
    bot_client6 = _FakeTelegramClient(
        batches=[[TelegramUpdate(update_id=7, chat_id=77, text=f"/approve {t6_id}")]]
    )
    bot6 = TelegramBotService(
        client=bot_client6,
        store=store6,
        orchestrator=orch6,
        config_resolver=lambda _p: cfg6_paused,
        allowed_chat_ids=[77],
    )
    bot6.poll_once()
    assert "Delivery:" not in bot_client6.sent_messages[-1]["text"]


# ---------------------------------------------------------------------------
# Spec 32 · Explicit human authorization for self-improvements & governance
# ---------------------------------------------------------------------------


def _set_git_remote(repo_path: Path, url: str, name: str = "origin") -> None:
    existing = subprocess.run(
        ["git", "-C", str(repo_path), "remote"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    if name in existing:
        subprocess.run(
            ["git", "-C", str(repo_path), "remote", "set-url", name, url],
            check=True,
            capture_output=True,
        )
    else:
        subprocess.run(
            ["git", "-C", str(repo_path), "remote", "add", name, url],
            check=True,
            capture_output=True,
        )


def _git_head_sha(repo_path: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(repo_path), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _make_gov_config(
    tmp_path: Path,
    repo_path: Path,
    *,
    governance: GovernanceConfig | None = None,
    auto_merge_low_risk: bool = True,
    merge_on_human_approval: bool = True,
    protected_paths: tuple[str, ...] = (),
) -> FactoryConfig:
    worktrees = tmp_path / "worktrees"
    worktrees.mkdir(parents=True, exist_ok=True)
    base = load_factory_config(repo_path=repo_path)
    wf_profile = FileWorkflowLoader().load("sdd", repo_path=repo_path)
    stages = tuple(
        replace(stage, commands=("test_cmd",)) if stage.id == "check" else stage
        for stage in wf_profile.stages
    )
    return replace(
        base,
        db_path=tmp_path / "factory.db",
        worktree_base_dir=worktrees,
        workflow="sdd",
        stages=stages,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd="python3 -c 'import app; assert app.ok()'",
            lint_cmd="python3 -c 'assert True'",
            e2e_cmd="N/A",
        ),
        roles={
            "discovery": RoleRoutingConfig(runner="stub", model="m1"),
            "spec_writer": RoleRoutingConfig(runner="stub", model="m1"),
            "builder": RoleRoutingConfig(runner="stub", model="m1"),
            "auditor": RoleRoutingConfig(runner="stub", model="m1"),
        },
        risk_policy=RiskPolicyConfig(
            auto_merge_low_risk=auto_merge_low_risk,
            protected_paths=protected_paths,
        ),
        delivery=DeliveryConfig(
            enabled=True,
            remote="origin",
            base_branch="main",
            draft_on_high_risk=True,
            merge_method="squash",
            delete_branch_on_merge=True,
            merge_on_human_approval=merge_on_human_approval,
        ),
        git_sync=replace(
            base.git_sync,
            merge_before_push=False,
            fetch_before_worktree=False,
        ),
        governance=governance or GovernanceConfig(),
    )


def test_ca1_config_rejects_repo_governance_and_blocks_self_improvement_and_mixed_pr(
    tmp_path: Path,
) -> None:
    # 1. Repo factory.yaml MUST NOT define governance (trusted global config only).
    repo = tmp_path / "factory-repo"
    _init_git_repo(repo)
    _set_git_remote(repo, "https://github.com/org/compass-factory.git")
    (repo / "factory.yaml").write_text(
        "governance:\n  protected_repos: []\n  require_verified_repo_identity: false\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigLoadError, match="governance"):
        CascadeConfigLoader().load(repo_path=repo)

    # 2. Global config CAN define governance, and repo cannot strip surfaces.
    global_yaml = tmp_path / "global.yaml"
    global_yaml.write_text(
        "governance:\n  protected_repos:\n    - https://github.com/org/compass-factory.git\n",
        encoding="utf-8",
    )
    (repo / "factory.yaml").write_text(
        "risk_policy:\n  auto_merge_low_risk: true\n  protected_paths: []\n"
        "delivery:\n  merge_on_human_approval: true\n",
        encoding="utf-8",
    )
    loaded = CascadeConfigLoader().load(repo_path=repo, global_config_path=global_yaml)
    assert loaded.governance.protected_repos == ("https://github.com/org/compass-factory.git",)
    assert loaded.risk_policy.auto_merge_low_risk is True
    assert loaded.delivery.merge_on_human_approval is True

    # 3. 1-line self-improvement on protected repo pauses with auto_merge=False even when
    # candidate modifies its own factory.yaml and legacy auto_merge flags are True.
    class _OneLineSelfEditRunner:
        name = "stub"

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: spec\n" in req.prompt:
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                (req.workspace_dir / "app.py").write_text(
                    "def ok() -> bool:\n    return True  # 1-line tweak\n", encoding="utf-8"
                )
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="One-line edit.")
            if "Stage: code_audit\n" in req.prompt:
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    cfg = _make_gov_config(
        tmp_path / "self",
        repo,
        governance=GovernanceConfig(
            protected_repos=("https://github.com/org/compass-factory.git",)
        ),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    reg = RunnerRegistry()
    reg.register("stub", _OneLineSelfEditRunner())
    pr = _RecordingPrDelivery()
    orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=reg,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr,
    )
    t_self = orch.enqueue_task(repo, "One-line self tweak", cfg)
    paused = orch.run_task(t_self.task_id, repo, cfg, auto_commit=True)
    assert paused.status is TaskStatus.AWAITING_APPROVAL
    assert pr.calls[-1]["auto_merge"] is False
    assert pr.calls[-1]["require_explicit_merge_authorization"] is True

    # 4. Mixed PR in a consumer repo (app.py + 1 governance surface) is protected & vetoed.
    consumer = tmp_path / "consumer-repo"
    _init_git_repo(consumer)
    _set_git_remote(consumer, "https://github.com/org/consumer-app.git")
    (consumer / ".github" / "workflows").mkdir(parents=True)
    (consumer / ".github" / "workflows" / "ci.yml").write_text("name: ci\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=consumer, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "add ci"], cwd=consumer, check=True, capture_output=True)

    class _MixedPrRunner:
        name = "stub"

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: spec\n" in req.prompt:
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                (req.workspace_dir / "app.py").write_text(
                    "def ok() -> bool:\n    return True  # feature\n", encoding="utf-8"
                )
                (req.workspace_dir / ".github" / "workflows" / "ci.yml").write_text(
                    "name: ci\n# edited\n", encoding="utf-8"
                )
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Mixed PR.")
            if "Stage: code_audit\n" in req.prompt:
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    cfg_c = _make_gov_config(tmp_path / "mixed", consumer)
    store_c = SqliteTaskStore(cfg_c.db_path)
    store_c.initialize()
    reg_c = RunnerRegistry()
    reg_c.register("stub", _MixedPrRunner())
    pr_c = _RecordingPrDelivery()
    orch_c = SddPipelineOrchestrator(
        store=store_c,
        runner_registry=reg_c,
        worktree_manager=GitWorktreeManager(cfg_c.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr_c,
    )
    t_mixed = orch_c.enqueue_task(consumer, "Mixed feature + CI tweak", cfg_c)
    paused_c = orch_c.run_task(t_mixed.task_id, consumer, cfg_c, auto_commit=True)
    assert paused_c.status is TaskStatus.AWAITING_APPROVAL
    assert pr_c.calls[-1]["auto_merge"] is False
    ev_c = orch_c._load_task_evidence(store_c.get_task(t_mixed.task_id))
    assert ev_c is not None and ev_c.merge_governance is not None
    assert ev_c.merge_governance.classification == "protected_surface"

    # Surface coverage check across policies, verifiers, workflows, hooks, permissions
    for sample in (
        "AGENTS.md",
        "CLAUDE.md",
        "factory.yaml",
        ".compass/config.yaml",
        ".agents/skills/x/SKILL.md",
        "docs/brain/architecture.md",
        "docs/brain/decisions/001.md",
        "docs/brain/operations/prod.md",
        "evals/suite.yaml",
        "pytest.ini",
        "pyproject.toml",
        "ruff.toml",
        ".github/workflows/deploy.yml",
        ".gitlab-ci.yml",
        "workflows/sdd.yaml",
        "deploy/release.sh",
        "scripts/release.py",
        ".githooks/pre-push",
        ".husky/pre-commit",
        ".pre-commit-config.yaml",
        "CODEOWNERS",
        "SECURITY.md",
    ):
        res = evaluate_merge_governance(
            [sample],
            GovernanceConfig(),
            repo_identity=RepoIdentity(
                repo_path="/tmp/consumer",
                git_common_dir="/tmp/consumer/.git",
                worktree_common_dir="/tmp/consumer/.git",
                normalized_remote="github.com/org/consumer",
            ),
        )
        assert res.protected is True, f"Expected {sample} to be protected"
        assert res.auto_merge_allowed is False


def test_ca2_alias_symlink_clone_and_uncertain_identity_fail_closed(tmp_path: Path) -> None:
    assert (
        normalize_repo_remote("git@github.com:Org/Compass-Factory.git")
        == "github.com/org/compass-factory"
    )
    assert (
        normalize_repo_remote("https://github.com/Org/Compass-Factory/pull/42")
        == "github.com/org/compass-factory"
    )
    assert normalize_repo_remote("file:///tmp/local-repo") is None
    assert normalize_repo_remote("not a valid remote") is None

    canonical = tmp_path / "canonical-repo"
    _init_git_repo(canonical)
    _set_git_remote(canonical, "https://github.com/org/protected-tool.git")
    symlink_alias = tmp_path / "alias-symlink"
    symlink_alias.symlink_to(canonical)

    clone_alias = tmp_path / "separate-clone"
    subprocess.run(
        ["git", "clone", str(canonical), str(clone_alias)],
        check=True,
        capture_output=True,
    )
    _set_git_remote(clone_alias, "git@github.com:Org/Protected-Tool.git")

    wt_mgr = GitWorktreeManager(tmp_path / "wt")

    # Symlink alias matches canonical local protected_repos entry
    alias_id = wt_mgr.inspect_repo_identity(symlink_alias)
    resolved_paths = wt_mgr.resolve_protected_repo_paths((str(canonical),))
    alias_eval = evaluate_merge_governance(
        ["app.py"],
        GovernanceConfig(protected_repos=(str(canonical),)),
        repo_identity=alias_id,
        resolved_protected_paths=resolved_paths,
    )
    assert alias_eval.classification == "protected_repo"
    assert alias_eval.auto_merge_allowed is False

    # Separate clone with equivalent normalized SSH remote matches the EXACT SAME
    # local-path GovernanceConfig policy used for canonical and symlink_alias.
    clone_id = wt_mgr.inspect_repo_identity(clone_alias)
    clone_eval = evaluate_merge_governance(
        ["app.py"],
        GovernanceConfig(protected_repos=(str(canonical),)),
        repo_identity=clone_id,
        resolved_protected_paths=resolved_paths,
    )
    assert clone_eval.classification == "protected_repo"
    assert clone_eval.auto_merge_allowed is False

    # Effective push URL mismatch (safe fetch URL, protected/different push URL) fails closed
    push_mismatch = tmp_path / "push-mismatch"
    _init_git_repo(push_mismatch)
    _set_git_remote(push_mismatch, "https://github.com/org/consumer-safe.git")
    subprocess.run(
        [
            "git",
            "-C",
            str(push_mismatch),
            "remote",
            "set-url",
            "--push",
            "origin",
            "git@github.com:org/compass-factory.git",
        ],
        check=True,
        capture_output=True,
    )
    pm_id = wt_mgr.inspect_repo_identity(push_mismatch)
    pm_eval = evaluate_merge_governance(
        ["app.py"], GovernanceConfig(), repo_identity=pm_id
    )
    assert pm_eval.identity_verified is False
    assert pm_eval.auto_merge_allowed is False
    assert any("ambiguous_remote_url" in r or "push" in r for r in pm_eval.uncertainty_reasons)

    # require_verified_repo_identity=False with for_merge=False MUST STILL veto contradictions
    # and ambiguous destinations during automatic evaluation.
    opt_out_gov = GovernanceConfig(require_verified_repo_identity=False)
    for bad_id in (
        pm_id,
        wt_mgr.inspect_repo_identity(
            canonical, existing_pr_url="https://github.com/other/repo/pull/9"
        ),
        wt_mgr.inspect_repo_identity(canonical, worktree_path=tmp_path / "no-remote-opt"),
    ):
        if bad_id.repo_path == str(canonical) and bad_id.worktree_path is not None:
            continue
        opt_eval = evaluate_merge_governance(
            ["app.py"],
            opt_out_gov,
            repo_identity=bad_id,
            pr_url=(
                "https://github.com/other/repo/pull/9"
                if bad_id.pr_url_remote is not None
                else None
            ),
            for_merge=False,
        )
        assert opt_eval.identity_verified is False
        assert opt_eval.auto_merge_allowed is False

    # Uncertain identity: missing remote when remote policy exists
    no_remote = tmp_path / "no-remote"
    _init_git_repo(no_remote)
    nr_id = wt_mgr.inspect_repo_identity(no_remote)
    nr_eval = evaluate_merge_governance(
        ["app.py"],
        GovernanceConfig(protected_repos=("github.com/org/protected-tool",)),
        repo_identity=nr_id,
    )
    assert nr_eval.classification == "uncertain_identity"
    assert nr_eval.identity_verified is False
    assert nr_eval.auto_merge_allowed is False

    # Uncertain identity: unnormalizable remote
    bad_remote = tmp_path / "bad-remote"
    _init_git_repo(bad_remote)
    _set_git_remote(bad_remote, "file:///tmp/ambiguous")
    br_id = wt_mgr.inspect_repo_identity(bad_remote)
    br_eval = evaluate_merge_governance(
        ["app.py"], GovernanceConfig(), repo_identity=br_id
    )
    assert br_eval.identity_verified is False
    assert br_eval.auto_merge_allowed is False

    # Uncertain identity: contradictory pr_url vs remote
    contra_id = wt_mgr.inspect_repo_identity(
        canonical, existing_pr_url="https://github.com/other/repo/pull/9"
    )
    contra_eval = evaluate_merge_governance(
        ["app.py"],
        GovernanceConfig(),
        repo_identity=contra_id,
        pr_url="https://github.com/other/repo/pull/9",
    )
    assert contra_eval.identity_verified is False
    assert "governance:uncertain_identity:pr_url_remote_mismatch" in contra_eval.triggered_reasons

    # Uncertain identity: mismatched worktree repo
    mismatch_id = wt_mgr.inspect_repo_identity(canonical, worktree_path=no_remote)
    mismatch_eval = evaluate_merge_governance(
        ["app.py"], GovernanceConfig(), repo_identity=mismatch_id
    )
    assert mismatch_eval.identity_verified is False
    assert mismatch_eval.auto_merge_allowed is False
    mismatch_opt_out = evaluate_merge_governance(
        ["app.py"],
        GovernanceConfig(require_verified_repo_identity=False),
        repo_identity=mismatch_id,
        for_merge=False,
    )
    assert mismatch_opt_out.identity_verified is False
    assert mismatch_opt_out.auto_merge_allowed is False


def test_ca3_explicit_human_approval_exclusions_revision_invalidation_and_audit_log(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "self-repo"
    _init_git_repo(repo)
    _set_git_remote(repo, "https://github.com/org/compass-factory.git")

    class _StubRunner:
        name = "stub"

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: spec\n" in req.prompt:
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                (req.workspace_dir / "app.py").write_text(
                    "def ok() -> bool:\n    return True  # v1\n", encoding="utf-8"
                )
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="v1")
            if "Stage: code_audit\n" in req.prompt:
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    cfg = _make_gov_config(
        tmp_path / "c",
        repo,
        governance=GovernanceConfig(protected_repos=("github.com/org/compass-factory",)),
        merge_on_human_approval=True,
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    reg = RunnerRegistry()
    reg.register("stub", _StubRunner())
    pr = _RecordingPrDelivery(pr_url="https://github.com/org/compass-factory/pull/32")
    orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=reg,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr,
    )
    task = orch.enqueue_task(repo, "Protected change", cfg, pause_after_spec=True)
    paused_spec = orch.run_task(task.task_id, repo, cfg, auto_commit=True)
    assert paused_spec.status is TaskStatus.AWAITING_APPROVAL
    # Approving intermediate spec checkpoint never triggers PR merge
    orch.approve_task(task.task_id, merge=True, config=cfg, approved_by="cli:alice")
    assert pr.calls == []

    paused_gate = orch.run_task(task.task_id, repo, cfg, auto_commit=True)
    assert paused_gate.status is TaskStatus.AWAITING_APPROVAL
    assert pr.calls[-1]["auto_merge"] is False
    wt_path = Path(paused_gate.worktree_path or "")
    approved_sha = _git_head_sha(wt_path)

    for actor in (
        "agent:builder",
        "cli:agent-builder",
        "github-actions[bot]",
        "cli:dependabot[bot]",
    ):
        with pytest.raises(MergeAuthorizationError) as denied:
            orch.approve_task(
                task.task_id,
                merge=True,
                config=cfg,
                approved_by=actor,
                expected_revision=approved_sha,
            )
        assert denied.value.status_code == 403
    with pytest.raises(MergeAuthorizationError, match="revision"):
        orch.approve_task(task.task_id, merge=True, config=cfg, approved_by="cli:alice")
    assert all(not call["auto_merge"] for call in pr.calls)

    # Wrong revision invalidates authorization
    with pytest.raises(MergeAuthorizationError):
        orch.approve_task(
            task.task_id,
            merge=True,
            config=cfg,
            approved_by="cli:alice",
            expected_revision="0" * 40,
        )

    # New commit after gate invalidates approval even if caller sends old SHA
    (wt_path / "app.py").write_text(
        "def ok() -> bool:\n    return True  # v2\n", encoding="utf-8"
    )
    subprocess.run(["git", "-C", str(wt_path), "add", "app.py"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(wt_path), "commit", "-m", "sneaky v2"],
        check=True,
        capture_output=True,
    )
    with pytest.raises(MergeAuthorizationError):
        orch.approve_task(
            task.task_id,
            merge=True,
            config=cfg,
            approved_by="cli:alice",
            expected_revision=approved_sha,
        )

    # A rejected request must never replace the candidate that actually passed review.
    with pytest.raises(MergeAuthorizationError):
        orch.approve_task(
            task.task_id, merge=True, config=cfg, approved_by="cli:alice",
            expected_revision=_git_head_sha(wt_path),
        )

    # Reset back to approved_sha to test approve without merge=True -> no merge even with
    # delivery.merge_on_human_approval=True!
    subprocess.run(
        ["git", "-C", str(wt_path), "reset", "--hard", approved_sha],
        check=True,
        capture_output=True,
    )
    completed_only = orch.approve_task(
        task.task_id,
        merge=None,  # Must NOT inherit merge_on_human_approval=True!
        config=cfg,
        approved_by="cli:alice",
    )
    assert completed_only.status is TaskStatus.COMPLETED
    assert pr.calls[-1]["auto_merge"] is False
    gov_steps = [s for s in store.list_step_runs(task.task_id) if s.runner == "merge_governance"]
    assert any("decision=approved_only" in (s.summary or "") for s in gov_steps)
    assert any("decision=invalidated" in (s.summary or "") for s in gov_steps)
    assert any("approved_by=cli:alice" in (s.summary or "") for s in gov_steps)

    # Second task: explicit merge=True + human actor + exact revision merges & logs audit trail
    task2 = orch.enqueue_task(repo, "Approved exact rev", cfg)
    paused2 = orch.run_task(task2.task_id, repo, cfg, auto_commit=True)
    sha2 = _git_head_sha(Path(paused2.worktree_path or ""))
    completed2 = orch.approve_task(
        task2.task_id,
        merge=True,
        config=cfg,
        approved_by="web:operator",
        expected_revision=sha2,
        expected_pr_url=paused2.pr_url,
    )
    assert completed2.status is TaskStatus.COMPLETED
    assert pr.calls[-1]["auto_merge"] is True
    auth = pr.calls[-1]["merge_authorization"]
    assert isinstance(auth, MergeAuthorization)
    assert auth.approved_by == "web:operator"
    assert auth.head_sha == sha2
    ev2 = orch._load_task_evidence(store.get_task(task2.task_id))
    assert ev2 is not None and ev2.merge_governance is not None
    assert ev2.merge_governance.approved_by == "web:operator"
    assert ev2.merge_governance.candidate_head_sha == sha2
    assert ev2.merge_governance.decision == "approved_merge"


def test_ca4_delivery_only_retry_cli_and_telegram_enforce_same_governance_veto(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "factory-ca4"
    _init_git_repo(repo)
    _set_git_remote(repo, "https://github.com/org/compass-factory.git")

    class _StubRunner:
        name = "stub"

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: spec\n" in req.prompt:
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                (req.workspace_dir / "app.py").write_text(
                    "def ok() -> bool:\n    return True  # ca4\n", encoding="utf-8"
                )
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")
            if "Stage: code_audit\n" in req.prompt:
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    cfg = _make_gov_config(
        tmp_path / "c4",
        repo,
        governance=GovernanceConfig(protected_repos=("github.com/org/compass-factory",)),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    reg = RunnerRegistry()
    reg.register("stub", _StubRunner())
    pr = _RecordingPrDelivery(pr_url="https://github.com/org/compass-factory/pull/33")
    orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=reg,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr,
    )
    task = orch.enqueue_task(repo, "Delivery only retry test", cfg)
    paused = orch.run_task(task.task_id, repo, cfg, auto_commit=True)
    assert paused.status is TaskStatus.AWAITING_APPROVAL
    # Simulate FAILED during delivery, then retry_task(..., target_stage="delivery")
    store.transition_task(task.task_id, TaskStatus.FAILED, current_stage="risk_gate", error="net")
    orch.retry_task(task.task_id, target_stage="delivery", config=cfg)
    retried = orch.run_task(task.task_id, repo, cfg, auto_commit=True)
    # Delivery-only retry MUST NOT auto-merge or complete; it pauses in AWAITING_APPROVAL!
    assert retried.status is TaskStatus.AWAITING_APPROVAL
    assert pr.calls[-1]["auto_merge"] is False
    sha = _git_head_sha(Path(retried.worktree_path or ""))

    # CLI approve with wrong --revision fails with non-zero exit code
    global_cfg = tmp_path / "global_ca4.yaml"
    global_cfg.write_text(
        f"worktree_base_dir: {cfg.worktree_base_dir}\n"
        f"db_path: {cfg.db_path}\n"
        "governance:\n  protected_repos:\n    - github.com/org/compass-factory\n"
        "delivery:\n  enabled: true\n  base_branch: main\n  merge_on_human_approval: true\n"
        "git_sync:\n  merge_before_push: false\n  fetch_before_worktree: false\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "compass_factory.cli._build_orchestrator",
        lambda *_args, **_kwargs: (store, orch),
    )
    cli_runner = CliRunner()
    bad_res = cli_runner.invoke(
        cli_app,
        [
            "approve",
            task.task_id,
            "--repo",
            str(repo),
            "--global-config",
            str(global_cfg),
            "--merge",
            "--revision",
            "1" * 40,
        ],
    )
    spoofed = cli_runner.invoke(
        cli_app,
        [
            "approve",
            task.task_id,
            "--repo",
            str(repo),
            "--global-config",
            str(global_cfg),
            "--merge",
            "--approved-by",
            "cli:another-operator",
        ],
    )
    assert spoofed.exit_code == 2
    message = Text.from_ansi(spoofed.output).plain
    assert "--approved-by must match the effective CLI account" in message
    assert bad_res.exit_code != 0
    assert "revision" in (bad_res.output or "").lower()
    assert store.get_task(task.task_id).status is TaskStatus.AWAITING_APPROVAL
    assert all(c["auto_merge"] is False for c in pr.calls)

    # Telegram notifier embeds short SHA in approve_merge:<task_id>:<short_sha>
    tg_client = _FakeTelegramClient()
    notifier = TelegramNotifier(client=tg_client, chat_ids=[77])
    notifier.notify(
        NotificationEvent(
            event_type="task_awaiting_approval",
            task_id=task.task_id,
            repo_path=str(repo),
            title="Protected",
            status=TaskStatus.AWAITING_APPROVAL,
            stage_id="risk_gate",
            total_cost_usd=0.01,
            message="protected",
            created_at="2026-12-22T00:00:00+00:00",
            pr_url=retried.pr_url,
            candidate_head_sha=sha,
            merge_governance_required=True,
        )
    )
    merge_cb = tg_client.sent_messages[0]["inline_keyboard"][1][0].callback_data
    assert merge_cb == f"approve_merge:{task.task_id}:{sha[:12]}"

    # Telegram callback with exact short SHA succeeds and records telegram:77
    bot_client = _FakeTelegramClient(
        batches=[
            [
                TelegramUpdate(
                    update_id=10,
                    chat_id=77,
                    callback_query_id="cb-gov",
                    callback_data=merge_cb,
                )
            ]
        ]
    )
    bot = TelegramBotService(
        client=bot_client,
        store=store,
        orchestrator=orch,
        config_resolver=lambda _p: cfg,
        allowed_chat_ids=[77],
    )
    bot.poll_once()
    assert store.get_task(task.task_id).status is TaskStatus.COMPLETED
    assert pr.calls[-1]["auto_merge"] is True
    assert pr.calls[-1]["merge_authorization"].approved_by == "telegram:77"


def test_ca5_gh_pr_delivery_strict_authorization_and_no_auto_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delivery = GhPrDelivery()
    pr_url = "https://github.com/org/compass-factory/pull/32"
    sha = "a" * 40

    # 1. auto_merge=False never calls gh pr merge
    cmds_no_merge: list[list[str]] = []

    def fake_no_merge(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmds_no_merge.append(list(cmd))
        if cmd[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps({"url": pr_url, "isDraft": True, "state": "OPEN"}),
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout=pr_url, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_no_merge)
    delivery.deliver_pr(
        worktree_path=tmp_path,
        branch_name="factory/task-32",
        title="T32",
        body="Body",
        delivery_config=DeliveryConfig(enabled=True),
        draft=True,
        auto_merge=False,
        existing_pr_url=pr_url,
        require_explicit_merge_authorization=True,
    )
    assert not any(c[:3] == ["gh", "pr", "merge"] for c in cmds_no_merge)

    # 2. Missing authorization or agent actor raises PrDeliveryError without calling gh pr merge
    with pytest.raises(PrDeliveryError, match="MergeAuthorization"):
        delivery.deliver_pr(
            worktree_path=tmp_path,
            branch_name="factory/task-32",
            title="T32",
            body="Body",
            delivery_config=DeliveryConfig(enabled=True),
            draft=False,
            auto_merge=True,
            existing_pr_url=pr_url,
            merge_authorization=None,
            require_explicit_merge_authorization=True,
        )
    for actor in ("agent:builder", "cli:agent-builder", "github-actions[bot]", "dependabot[bot]"):
        with pytest.raises(PrDeliveryError, match="human operator"):
            delivery.deliver_pr(
                worktree_path=tmp_path,
                branch_name="factory/task-32",
                title="T32",
                body="Body",
                delivery_config=DeliveryConfig(enabled=True),
                draft=False,
                auto_merge=True,
                existing_pr_url=pr_url,
                merge_authorization=MergeAuthorization(
                    approved_by=actor, head_sha=sha, pr_url=pr_url
                ),
                require_explicit_merge_authorization=True,
            )

    # 3. Divergent remote headRefOid aborts BEFORE gh pr merge (and before gh pr ready!)
    cmds_div: list[list[str]] = []

    def fake_divergent(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmds_div.append(list(cmd))
        if cmd[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {"url": pr_url, "isDraft": True, "state": "OPEN", "headRefOid": "b" * 40}
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_divergent)
    with pytest.raises(PrDeliveryError, match="headRefOid") as div_exc:
        delivery.deliver_pr(
            worktree_path=tmp_path,
            branch_name="factory/task-32",
            title="T32",
            body="Body",
            delivery_config=DeliveryConfig(enabled=True),
            draft=False,
            auto_merge=True,
            existing_pr_url=pr_url,
            merge_authorization=MergeAuthorization(
                approved_by="cli:alice", head_sha=sha, pr_url=pr_url
            ),
            require_explicit_merge_authorization=True,
        )
    assert div_exc.value.status_code == 409
    assert div_exc.value.reason_code == "remote_revision_mismatch"
    assert not any(c[:3] == ["gh", "pr", "merge"] for c in cmds_div)
    assert not any(c[:3] == ["gh", "pr", "ready"] for c in cmds_div)

    # 4. Matching headRefOid uses --match-head-commit <sha> and NEVER falls back to --auto
    cmds_ok: list[list[str]] = []

    def fake_pending_checks(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmds_ok.append(list(cmd))
        if cmd[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=json.dumps(
                    {"url": pr_url, "isDraft": False, "state": "OPEN", "headRefOid": sha}
                ),
                stderr="",
            )
        if cmd[:3] == ["gh", "pr", "merge"]:
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr="Pull request is not mergeable: required status check 'ci' pending",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_pending_checks)
    with pytest.raises(PrDeliveryError, match="required status check"):
        delivery.deliver_pr(
            worktree_path=tmp_path,
            branch_name="factory/task-32",
            title="T32",
            body="Body",
            delivery_config=DeliveryConfig(enabled=True, merge_method="squash"),
            draft=False,
            auto_merge=True,
            existing_pr_url=pr_url,
            merge_authorization=MergeAuthorization(
                approved_by="cli:alice", head_sha=sha, pr_url=pr_url
            ),
            require_explicit_merge_authorization=True,
        )
    merge_cmds = [c for c in cmds_ok if c[:3] == ["gh", "pr", "merge"]]
    assert len(merge_cmds) == 1
    assert "--match-head-commit" in merge_cmds[0]
    assert sha in merge_cmds[0]
    assert "--auto" not in merge_cmds[0]
    # The protected PR is already published by the gate. Approval must never
    # overwrite a different remote head or mark an already-ready PR ready again.
    for commands in (cmds_div, cmds_ok):
        assert not any(c[0] == "git" and "push" in c for c in commands)
        assert not any(c[:3] == ["gh", "pr", "ready"] for c in commands)


def test_ca6_credential_env_and_mount_isolation_across_local_and_docker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    leaked_env = {
        "GH_TOKEN": "ghp_secret",
        "GITHUB_TOKEN": "gho_secret",
        "GH_ENTERPRISE_TOKEN": "ghe_secret",
        "GITHUB_ENTERPRISE_TOKEN": "ghes_secret",
        "COMPASS_WEB_TOKEN": "web_secret",
        "COMPASS_TELEGRAM_BOT_TOKEN": "tg_secret",
        "TELEGRAM_BOT_TOKEN": "tg2_secret",
        "GIT_ASKPASS": "/tmp/askpass",
        "SSH_ASKPASS": "/tmp/ssh-askpass",
        "SSH_AUTH_SOCK": "/tmp/agent.sock",
        "GIT_CONFIG_KEY_0": "http.extraheader",
        "GIT_CONFIG_VALUE_0": "Authorization: bearer secret",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_PARAMETERS": "'url.https://x.insteadOf=y'",
        "GH_CONFIG_DIR": "/tmp/host-gh-config",
    }
    for k, v in leaked_env.items():
        monkeypatch.setenv(k, v)

    probe_script = (
        "import json, os; "
        "print(json.dumps({k: v for k, v in os.environ.items() "
        "if any(p in k for p in ('TOKEN', 'ASKPASS', 'SSH_AUTH_SOCK', 'GIT_CONFIG', "
        "'GH_CONFIG_DIR', 'GIT_TERMINAL_PROMPT'))}))"
    )

    # 1. runner_common.execute_subprocess
    out = execute_subprocess(["python3", "-c", probe_script], cwd=tmp_path, timeout_sec=10)
    seen = json.loads(out.stdout)
    for forbidden in leaked_env:
        if forbidden == "GH_CONFIG_DIR":
            assert seen.get("GH_CONFIG_DIR") != "/tmp/host-gh-config"
        else:
            assert forbidden not in seen, f"{forbidden} leaked into execute_subprocess"
    assert seen.get("GIT_TERMINAL_PROMPT") == "0"

    # 2. run_cli_command
    class _DummyParser:
        def __call__(self, stdout: str) -> Any:
            from compass_factory.adapters.runner_common import ParsedCliPayload

            return ParsedCliPayload(
                output=stdout,
                input_tokens=0,
                output_tokens=0,
                cached_tokens=0,
                cost_usd=0.0,
                is_error=False,
                error_message=None,
            )

    res = run_cli_command(
        runner_name="dummy",
        binary="python3",
        cmd=["python3", "-c", probe_script],
        request=RunRequest(workspace_dir=tmp_path, prompt="hi", env_overrides=leaked_env),
        parser=_DummyParser(),
    )
    seen_cli = json.loads(res.output)
    assert "GH_TOKEN" not in seen_cli and "GIT_CONFIG_KEY_0" not in seen_cli

    # 3. SubprocessChecker
    report = SubprocessChecker().run_commands(
        workspace_dir=tmp_path,
        commands=(f'python3 -c "{probe_script}"',),
        command_config=VerificationCommands(),
        timeout_sec=10,
        extra_env=leaked_env,
    )
    assert report.passed
    seen_chk = json.loads(report.results[0].stdout)
    assert "GH_TOKEN" not in seen_chk and "COMPASS_WEB_TOKEN" not in seen_chk

    # 4. worktree_setup_cmd in GitWorktreeManager
    repo = tmp_path / "setup-repo"
    _init_git_repo(repo)
    env_dump = tmp_path / "setup_env.json"
    setup_cmd = (
        f"python3 -c \"import json,os; open('{env_dump}','w').write(json.dumps("
        "{k:v for k,v in os.environ.items()}))\""
    )
    GitWorktreeManager(tmp_path / "wt").create_worktree(
        repo, "task-env", setup_cmd=setup_cmd
    )
    seen_setup = json.loads(env_dump.read_text(encoding="utf-8"))
    for forbidden in leaked_env:
        if forbidden == "GH_CONFIG_DIR":
            assert seen_setup.get("GH_CONFIG_DIR") != "/tmp/host-gh-config"
        else:
            assert forbidden not in seen_setup, f"{forbidden} leaked into worktree_setup_cmd"

    # 5. DockerAgentRunner & DockerChecker denylist + forbidden credential mounts
    for secret in ("GH_TOKEN", "GITHUB_TOKEN", "COMPASS_WEB_TOKEN", "GIT_ASKPASS", "SSH_ASKPASS"):
        assert secret in SECRET_ENV_DENYLIST
    for bad_mount in (
        "/home/op/.config/gh",
        "/home/op/.config/gh/hosts.yml",
        "/home/op/.git-credentials",
        "/home/op/.netrc",
        "/home/op/.ssh",
    ):
        assert is_forbidden_mount_path(bad_mount), f"Expected forbidden mount: {bad_mount}"

    class _InnerStub:
        name = "stub"
        default_cooldown_sec = 60

        def build_command(self, request: RunRequest) -> list[str]:
            return ["stub-cli", "--cwd", str(request.workspace_dir)]

        def parse_stdout(self, stdout: str) -> Any:
            raise NotImplementedError

        def run(self, request: RunRequest) -> RunResult:
            raise NotImplementedError

    docker_runner = DockerAgentRunner(
        _InnerStub(),
        DockerRunnerConfig(
            enabled=True,
            image="runner:test",
            env_passthrough=tuple(leaked_env.keys()),
            extra_mounts=(
                DockerMountSpec(source="/home/op/.config/gh", target="/home/x/.config/gh"),
                DockerMountSpec(source="/home/op/.ssh", target="/home/x/.ssh"),
                DockerMountSpec(source="/home/op/.netrc", target="/home/x/.netrc"),
            ),
        ),
    )
    docker_cmd = docker_runner.build_docker_command(
        RunRequest(workspace_dir=tmp_path, prompt="x", env_overrides=leaked_env),
        "c-test",
    )
    cmd_str = " ".join(docker_cmd)
    for key in leaked_env:
        assert f"-e {key}=" not in cmd_str
    for mount_frag in (".config/gh", ".ssh", ".netrc", ".git-credentials", "hosts.yml"):
        assert mount_frag not in cmd_str

    chk_cmd = DockerChecker().build_docker_command(
        workspace_dir=tmp_path,
        resolved_cmd="pytest",
        container_name="v-test",
        config=VerifyDockerConfig(
            enabled=True,
            image="verify:test",
            env_passthrough=tuple(leaked_env.keys()),
            extra_mounts=(
                DockerMountSpec(
                    source="/home/op/.git-credentials",
                    target="/root/.git-credentials",
                ),
            ),
        ),
        extra_env=leaked_env,
    )
    chk_str = " ".join(chk_cmd)
    for key in leaked_env:
        assert f"-e {key}=" not in chk_str
    assert ".git-credentials" not in chk_str


def test_ca1_ca4_diff_inspection_failure_blocks_auto_merge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pure seam: diff_inspection_failed=True always vetoes even with require_verified=False
    ev_fail = evaluate_merge_governance(
        (),
        GovernanceConfig(require_verified_repo_identity=False),
        diff_inspection_failed=True,
        for_merge=False,
    )
    assert ev_fail.identity_verified is False
    assert ev_fail.requires_explicit_merge_approval is True
    assert ev_fail.auto_merge_allowed is False
    assert "governance:uncertain_identity:diff_inspection_failed" in ev_fail.triggered_reasons

    # Orchestrator seam: delivery-only retry on low-risk consumer MUST block auto_merge
    # if inspect_diff raises instead of treating failure as zero protected changes.
    repo = tmp_path / "consumer-diff-fail"
    _init_git_repo(repo)
    _set_git_remote(repo, "https://github.com/org/consumer-app.git")

    class _StubRunner:
        name = "stub"

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: spec\n" in req.prompt:
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                (req.workspace_dir / "app.py").write_text(
                    "def ok() -> bool:\n    return True  # safe\n", encoding="utf-8"
                )
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")
            if "Stage: code_audit\n" in req.prompt:
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    cfg = _make_gov_config(tmp_path / "cd", repo, governance=GovernanceConfig())
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    reg = RunnerRegistry()
    reg.register("stub", _StubRunner())
    class _FlakyThenRecordingPr:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []
            self.fail_once = True

        def deliver_pr(self, **kwargs: Any) -> PrDeliveryResult:
            self.calls.append(dict(kwargs))
            if self.fail_once:
                self.fail_once = False
                raise PrDeliveryError("transient network error")
            return PrDeliveryResult(
                branch_name=kwargs["branch_name"],
                pr_url="https://github.com/org/consumer-app/pull/10",
                draft=bool(kwargs.get("draft")),
                merged=bool(kwargs.get("auto_merge")),
                action="pr_merged" if kwargs.get("auto_merge") else "draft_created",
            )

    pr = _FlakyThenRecordingPr()
    wt_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=reg,
        worktree_manager=wt_mgr,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr,
    )
    task = orch.enqueue_task(repo, "Low risk retry", cfg, **confirmed("Low risk retry", cfg))
    failed = orch.run_task(task.task_id, repo, cfg, auto_commit=True)
    assert failed.status is TaskStatus.FAILED
    assert pr.calls[-1]["auto_merge"] is True

    # Delivery-only retry while inspect_diff fails MUST block auto_merge
    orch.retry_task(task.task_id, target_stage="delivery", config=cfg)

    def _boom(*_args: Any, **_kwargs: Any) -> tuple[list[str], int, int]:
        raise RuntimeError("git diff unavailable")

    monkeypatch.setattr(wt_mgr, "inspect_diff", _boom)
    retried = orch.run_task(task.task_id, repo, cfg, auto_commit=True)
    assert retried.status is TaskStatus.AWAITING_APPROVAL
    assert pr.calls[-1]["auto_merge"] is False
    ev = orch._load_task_evidence(store.get_task(task.task_id))
    assert ev is not None and ev.merge_governance is not None
    assert "governance:uncertain_identity:diff_inspection_failed" in (
        ev.merge_governance.triggered_reasons
    )


def test_ca6_docker_mounts_block_symlinks_and_parent_credential_dirs(tmp_path: Path) -> None:
    fake_home = tmp_path / "fake_home"
    gh_dir = fake_home / ".config" / "gh"
    gh_dir.mkdir(parents=True)
    (gh_dir / "hosts.yml").write_text("github.com:\n  oauth_token: fake\n", encoding="utf-8")
    ssh_dir = fake_home / ".ssh"
    ssh_dir.mkdir()
    (ssh_dir / "id_ed25519").write_text("fake-key", encoding="utf-8")
    netrc = fake_home / ".netrc"
    netrc.write_text("machine github.com password fake", encoding="utf-8")

    # Symlinks pointing to credential stores (file, dir, and dangling)
    link_gh = tmp_path / "safe_gh_alias"
    link_gh.symlink_to(gh_dir)
    link_netrc = tmp_path / "safe_netrc_alias"
    link_netrc.symlink_to(netrc)
    link_dangling = tmp_path / "safe_dangling_ssh"
    link_dangling.symlink_to(tmp_path / "nonexistent" / ".ssh" / "id_rsa")

    # Wrapper directory containing a nested symlink to credentials
    wrapper = tmp_path / "wrapper_dir"
    wrapper.mkdir()
    (wrapper / "nested_link").symlink_to(gh_dir)

    # Clean safe cache directory must remain allowed
    safe_cache = tmp_path / "safe_cache"
    safe_cache.mkdir()
    (safe_cache / "tool.txt").write_text("ok", encoding="utf-8")
    assert is_forbidden_mount_path(str(safe_cache)) is False

    for bad in (
        str(fake_home),
        str(fake_home / ".config"),
        str(link_gh),
        str(link_netrc),
        str(link_dangling),
        str(wrapper),
    ):
        assert is_forbidden_mount_path(bad) is True, f"Expected forbidden mount: {bad}"

    class _InnerStub:
        name = "stub"
        default_cooldown_sec = 60

        def build_command(self, request: RunRequest) -> list[str]:
            return ["stub-cli", "--cwd", str(request.workspace_dir)]

        def parse_stdout(self, stdout: str) -> Any:
            raise NotImplementedError

        def run(self, request: RunRequest) -> RunResult:
            raise NotImplementedError

    mounts = (
        DockerMountSpec(source=str(fake_home), target="/home/x/home"),
        DockerMountSpec(source=str(fake_home / ".config"), target="/home/x/cfg"),
        DockerMountSpec(source=str(link_gh), target="/home/x/gh"),
        DockerMountSpec(source=str(link_netrc), target="/home/x/netrc"),
        DockerMountSpec(source=str(link_dangling), target="/home/x/dangling"),
        DockerMountSpec(source=str(wrapper), target="/home/x/wrapper"),
        DockerMountSpec(source=str(safe_cache), target="/opt/cache", read_only=True),
    )
    runner = DockerAgentRunner(
        _InnerStub(),
        DockerRunnerConfig(enabled=True, image="runner:test", extra_mounts=mounts),
    )
    rejected = runner.run(RunRequest(workspace_dir=tmp_path, prompt="x"))
    assert rejected.status == RunStatus.ERROR and rejected.exit_code == 125
    checker = DockerChecker()
    report = checker.run_commands(
        tmp_path,
        ("test",),
        VerificationCommands(test_cmd="pytest"),
        30,
        verify_docker=VerifyDockerConfig(enabled=True),
    )
    assert not report.passed and report.results[0].exit_code == 125
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    docker_cmd = runner.build_docker_command(
        RunRequest(workspace_dir=workspace, prompt="x"), "c-sym"
    )
    cmd_str = " ".join(docker_cmd)
    for bad_target in (
        "/home/x/home",
        "/home/x/cfg",
        "/home/x/gh",
        "/home/x/netrc",
        "/home/x/dangling",
        "/home/x/wrapper",
    ):
        assert bad_target not in cmd_str
    assert "/opt/cache:ro" in cmd_str

    chk_cmd = DockerChecker().build_docker_command(
        workspace_dir=workspace,
        resolved_cmd="pytest",
        container_name="v-sym",
        config=VerifyDockerConfig(enabled=True, image="verify:test", extra_mounts=mounts),
    )
    chk_str = " ".join(chk_cmd)
    for bad_target in (
        "/home/x/home",
        "/home/x/cfg",
        "/home/x/gh",
        "/home/x/netrc",
        "/home/x/dangling",
        "/home/x/wrapper",
    ):
        assert bad_target not in chk_str
    assert "/opt/cache:ro" in chk_str


def test_ca3_ca4_divergent_remote_head_invalidates_and_non_authorizing_checkpoints(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "gov-checkpoints"
    _init_git_repo(repo)
    _set_git_remote(repo, "https://github.com/org/compass-factory.git")
    gov = GovernanceConfig(protected_repos=("github.com/org/compass-factory",))
    pr_url = "https://github.com/org/compass-factory/pull/34"

    class _CheckpointsRunner:
        name = "stub"

        def __init__(self) -> None:
            self.build_count = 0
            self.fail_cooldown_once = False
            self.emit_decision_once = False

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: discovery\n" in req.prompt or req.prompt.startswith("You are"):
                return RunResult(
                    status=RunStatus.SUCCESS,
                    exit_code=0,
                    output="Brief ready.",
                )
            if "Stage: spec\n" in req.prompt:
                if self.emit_decision_once:
                    self.emit_decision_once = False
                    return RunResult(
                        status=RunStatus.SUCCESS,
                        exit_code=0,
                        output=(
                            "SPEC_DECISION: NEEDS_HUMAN_DECISION\n"
                            "SUMMARY: Pick strategy\n"
                            "OPTIONS:\n"
                            "1. Keep safe guard\n"
                            "2. Alternate safe guard\n"
                        ),
                    )
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                self.build_count += 1
                if self.fail_cooldown_once:
                    self.fail_cooldown_once = False
                    return RunResult(
                        status=RunStatus.COOLDOWN,
                        exit_code=1,
                        output="",
                        error="rate limit exceeded",
                        retry_after_sec=1,
                    )
                (req.workspace_dir / "app.py").write_text(
                    f"def ok() -> bool:\n    return True  # build-{self.build_count}\n",
                    encoding="utf-8",
                )
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")
            if "Stage: code_audit\n" in req.prompt:
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    cfg = _make_gov_config(tmp_path / "cc", repo, governance=gov, merge_on_human_approval=True)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    stub = _CheckpointsRunner()
    reg = RunnerRegistry()
    reg.register("stub", stub)
    pr = _RecordingPrDelivery(pr_url=pr_url)
    wt_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=reg,
        worktree_manager=wt_mgr,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr,
    )

    # 1. Confirming Discovery on protected repo never grants merge permission
    disc = DiscoveryService(
        store=store,
        orchestrator=orch,
        runner_registry=reg,
        worktree_manager=wt_mgr,
    )
    sess, _disc_reply = disc.start_session(
        chat_id=101,
        repo_alias="factory",
        repo_path=repo,
        initial_idea="1-line protected improvement",
        config=cfg,
    )
    _done_sess, disc_task = disc.confirm_session(session_id=sess.session_id, config=cfg)
    disc_paused = orch.run_task(disc_task.task_id, repo, cfg, auto_commit=True)
    assert disc_paused.status is TaskStatus.AWAITING_APPROVAL
    assert pr.calls[-1]["auto_merge"] is False

    # 2. decide (NEEDS_HUMAN_DECISION) never triggers merge
    stub.emit_decision_once = True
    dec_task = orch.enqueue_task(repo, "Needs decision", cfg)
    dec_paused = orch.run_task(dec_task.task_id, repo, cfg, auto_commit=True)
    assert dec_paused.status is TaskStatus.AWAITING_APPROVAL
    assert dec_paused.pending_decision_json
    before_calls = len(pr.calls)
    orch.choose_decision_option(dec_task.task_id, 1, config=cfg)
    assert len(pr.calls) == before_calls

    # 3. budget_breaker pause approval with merge=True never triggers merge
    budget_task = orch.enqueue_task(repo, "Budget pause", cfg)
    store.transition_task(budget_task.task_id, TaskStatus.RUNNING, current_stage="build")
    store.record_step_run(
        budget_task.task_id,
        StepRunInput(stage_id="build", runner="budget_breaker", status="paused", summary="cap"),
    )
    store.transition_task(
        budget_task.task_id, TaskStatus.AWAITING_APPROVAL, current_stage="build"
    )
    budget_resumed = orch.approve_task(
        budget_task.task_id, merge=True, config=cfg, approved_by="cli:alice"
    )
    assert budget_resumed.status is TaskStatus.QUEUED
    assert len(pr.calls) == before_calls

    # 4. Feedback invalidates prior revision
    sha_v1 = _git_head_sha(Path(disc_paused.worktree_path or ""))
    orch.feedback_task(disc_task.task_id, "Adjust comment", config=cfg)
    disc_v2 = orch.run_task(disc_task.task_id, repo, cfg, auto_commit=True)
    assert disc_v2.status is TaskStatus.AWAITING_APPROVAL
    sha_v2 = _git_head_sha(Path(disc_v2.worktree_path or ""))
    assert sha_v2 != sha_v1
    with pytest.raises(MergeAuthorizationError) as fb_exc:
        orch.approve_task(
            disc_task.task_id,
            merge=True,
            config=cfg,
            approved_by="cli:alice",
            expected_revision=sha_v1,
            expected_pr_url=pr_url,
        )
    assert fb_exc.value.status_code == 409
    assert all(c["auto_merge"] is False for c in pr.calls)

    # 5. Divergent remote headRefOid during approve_task records invalidation & raises 409
    class _DivergentPrDelivery:
        def deliver_pr(self, **_kwargs: Any) -> PrDeliveryResult:
            raise PrDeliveryError(
                "Refusing merge: remote headRefOid 'bbbbbbbb' does not match authorized revision.",
                reason_code="remote_revision_mismatch",
                status_code=409,
            )

    orch_div = SddPipelineOrchestrator(
        store=store,
        runner_registry=reg,
        worktree_manager=wt_mgr,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=_DivergentPrDelivery(),
    )
    with pytest.raises(MergeAuthorizationError) as div_exc:
        orch_div.approve_task(
            disc_task.task_id,
            merge=True,
            config=cfg,
            approved_by="web:operator",
            expected_revision=sha_v2,
            expected_pr_url=pr_url,
        )
    assert div_exc.value.status_code == 409
    assert div_exc.value.reason_code == "remote_revision_mismatch"
    ev_div = orch._load_task_evidence(store.get_task(disc_task.task_id))
    assert ev_div is not None and ev_div.merge_governance is not None
    assert ev_div.merge_governance.decision == "invalidated"
    gov_steps = [
        s for s in store.list_step_runs(disc_task.task_id) if s.runner == "merge_governance"
    ]
    assert any("decision=invalidated" in (s.summary or "") for s in gov_steps)

    # 6. Resumption after PAUSED_COOLDOWN still enforces governance veto
    stub.fail_cooldown_once = True
    cd_task = orch.enqueue_task(repo, "Cooldown protected", cfg)
    cd_paused = orch.run_task(cd_task.task_id, repo, cfg, auto_commit=True)
    assert cd_paused.status is TaskStatus.PAUSED_COOLDOWN
    cd_resumed = orch.run_task(cd_task.task_id, repo, cfg, auto_commit=True)
    assert cd_resumed.status is TaskStatus.AWAITING_APPROVAL
    assert pr.calls[-1]["auto_merge"] is False


def test_ca3_git_sync_revision_change_invalidates_approval(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "sync-repo"
    _init_git_repo(repo)
    _set_git_remote(repo, "https://github.com/org/compass-factory.git")

    class _SyncRunner:
        name = "stub"

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: spec\n" in req.prompt:
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                (req.workspace_dir / "app.py").write_text(
                    "def ok() -> bool:\n    return True  # task\n", encoding="utf-8"
                )
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")
            if "Stage: code_audit\n" in req.prompt:
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    base_cfg = _make_gov_config(
        tmp_path / "cs",
        repo,
        governance=GovernanceConfig(protected_repos=("github.com/org/compass-factory",)),
    )
    store = SqliteTaskStore(base_cfg.db_path)
    store.initialize()
    reg = RunnerRegistry()
    reg.register("stub", _SyncRunner())
    pr = _RecordingPrDelivery(pr_url="https://github.com/org/compass-factory/pull/35")
    wt_mgr = GitWorktreeManager(base_cfg.worktree_base_dir)
    orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=reg,
        worktree_manager=wt_mgr,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr,
    )
    task = orch.enqueue_task(repo, "Sync invalidates approval", base_cfg)
    paused = orch.run_task(task.task_id, repo, base_cfg, auto_commit=True)
    assert paused.status is TaskStatus.AWAITING_APPROVAL
    wt_path = Path(paused.worktree_path or "")
    pre_sync_sha = _git_head_sha(wt_path)

    # Enable merge_before_push for approve_task and simulate upstream commit merged by git_sync.
    sync_cfg = replace(
        base_cfg,
        git_sync=GitSyncConfig(
            fetch_before_worktree=False,
            merge_before_push=True,
        ),
    )

    def _fake_merge_remote_default(**kwargs: Any) -> Any:
        from compass_factory.core.models import MergeSyncResult, MergeSyncStatus

        target_wt: Path = kwargs["worktree_path"]
        (target_wt / "upstream.txt").write_text("upstream commit during sync\n", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(target_wt), "add", "upstream.txt"], check=True, capture_output=True
        )
        subprocess.run(
            ["git", "-C", str(target_wt), "commit", "-m", "merge upstream main"],
            check=True,
            capture_output=True,
        )
        return MergeSyncResult(
            status=MergeSyncStatus.MERGED,
            target_ref="origin/main",
            commit_sha=_git_head_sha(target_wt),
            target_sha=_git_head_sha(target_wt),
        )

    monkeypatch.setattr(wt_mgr, "merge_remote_default", _fake_merge_remote_default)

    calls_before = len(pr.calls)
    with pytest.raises(MergeAuthorizationError) as sync_exc:
        orch.approve_task(
            task.task_id,
            merge=True,
            config=sync_cfg,
            approved_by="cli:alice",
            expected_revision=pre_sync_sha,
            expected_pr_url=paused.pr_url,
        )
    assert sync_exc.value.status_code == 409
    assert sync_exc.value.reason_code == "revision_mismatch"
    assert len(pr.calls) == calls_before
    ev_sync = orch._load_task_evidence(store.get_task(task.task_id))
    assert ev_sync is not None and ev_sync.merge_governance is not None
    assert ev_sync.merge_governance.decision == "invalidated"


def test_ca4_web_api_approve_protected_and_409_on_divergent_revision(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from compass_factory.adapters.web_api import WebAppContext, create_web_app

    repo = tmp_path / "api-protected"
    _init_git_repo(repo)
    _set_git_remote(repo, "https://github.com/org/compass-factory.git")
    pr_url = "https://github.com/org/compass-factory/pull/36"

    class _StubRunner:
        name = "stub"

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: spec\n" in req.prompt:
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                (req.workspace_dir / "app.py").write_text(
                    "def ok() -> bool:\n    return True  # api\n", encoding="utf-8"
                )
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")
            if "Stage: code_audit\n" in req.prompt:
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Done.")

    cfg = _make_gov_config(
        tmp_path / "ca",
        repo,
        governance=GovernanceConfig(protected_repos=("github.com/org/compass-factory",)),
        merge_on_human_approval=True,
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    reg = RunnerRegistry()
    reg.register("stub", _StubRunner())
    pr = _RecordingPrDelivery(pr_url=pr_url)
    wt_mgr = GitWorktreeManager(cfg.worktree_base_dir)
    orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=reg,
        worktree_manager=wt_mgr,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr,
    )
    task = orch.enqueue_task(repo, "API protected change", cfg)
    paused = orch.run_task(task.task_id, repo, cfg, auto_commit=True)
    sha = _git_head_sha(Path(paused.worktree_path or ""))

    global_cfg = tmp_path / "global_api_gov.yaml"
    global_cfg.write_text(
        f"worktree_base_dir: {cfg.worktree_base_dir}\n"
        f"db_path: {cfg.db_path}\n"
        "governance:\n  protected_repos:\n    - github.com/org/compass-factory\n"
        "delivery:\n  enabled: true\n  base_branch: main\n  merge_on_human_approval: true\n"
        "git_sync:\n  merge_before_push: false\n  fetch_before_worktree: false\n",
        encoding="utf-8",
    )

    def _build_client(orchestrator: SddPipelineOrchestrator) -> TestClient:
        return TestClient(
            create_web_app(
                WebAppContext(
                    config=cfg,
                    config_loader=CascadeConfigLoader(),
                    store=store,
                    orchestrator=orchestrator,
                    discovery_service=DiscoveryService(
                        store=store,
                        orchestrator=orchestrator,
                        runner_registry=reg,
                        worktree_manager=wt_mgr,
                    ),
                    artifact_store=LocalArtifactStore(cfg.artifacts),
                    live_log_sink=JsonlLiveLogSink(tmp_path / "logs"),
                    workflow_loader=FileWorkflowLoader(),
                    worktree_manager=wt_mgr,
                    events_path=tmp_path / "events.jsonl",
                    global_config_path=global_cfg,
                    insecure_dev=True,
                    backlog_service=None,
                )
            )
        )

    client = _build_client(orch)
    # 1. Wrong expected_revision -> 409
    bad_rev = client.post(
        f"/api/tasks/{task.task_id}/approve",
        json={
            "note": "bad rev",
            "merge": True,
            "expected_revision": "0" * 40,
            "expected_pr_url": pr_url,
        },
    )
    assert bad_rev.status_code == 409

    # 2. Divergent remote headRefOid -> 409 (NOT 502)
    class _DivPr:
        def deliver_pr(self, **_kwargs: Any) -> PrDeliveryResult:
            raise PrDeliveryError(
                "Refusing merge: remote headRefOid mismatch.",
                reason_code="remote_revision_mismatch",
                status_code=409,
            )

    div_orch = SddPipelineOrchestrator(
        store=store,
        runner_registry=reg,
        worktree_manager=wt_mgr,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=_DivPr(),
    )
    div_resp = _build_client(div_orch).post(
        f"/api/tasks/{task.task_id}/approve",
        json={
            "note": "diverged",
            "merge": True,
            "expected_revision": sha,
            "expected_pr_url": pr_url,
        },
    )
    assert div_resp.status_code == 409

    # 3. Matching revision and PR URL merges with web:operator
    ok_resp = client.post(
        f"/api/tasks/{task.task_id}/approve",
        json={
            "note": "Ship exact",
            "merge": True,
            "expected_revision": sha,
            "expected_pr_url": pr_url,
        },
    )
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json()["task"]["status"] == "COMPLETED"
    assert pr.calls[-1]["auto_merge"] is True
    assert pr.calls[-1]["merge_authorization"].approved_by == "web:operator"


def test_ca1_non_ascii_protected_workflow_path_is_protected(tmp_path: Path) -> None:
    """Real Git repo with non-ASCII tracked workflow file must not bypass merge governance."""
    repo = tmp_path / "non-ascii-repo"
    _init_git_repo(repo)
    _set_git_remote(repo, "https://github.com/org/consumer-app.git")
    wf = repo / ".github" / "workflows" / "verificación.yml"
    wf.parent.mkdir(parents=True, exist_ok=True)
    wf.write_text("name: verificación\non: push\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "add non-ascii workflow"],
        check=True,
        capture_output=True,
    )
    # Explicitly force default Git quotePath=true to verify -z avoids escaped quoted paths.
    subprocess.run(
        ["git", "-C", str(repo), "config", "core.quotePath", "true"],
        check=True,
        capture_output=True,
    )
    wf.write_text("name: verificación\non: [push, pull_request]\n", encoding="utf-8")

    wt_mgr = GitWorktreeManager(tmp_path / "worktrees")
    files, added, deleted = wt_mgr.inspect_diff(repo, base_ref="HEAD")
    assert ".github/workflows/verificación.yml" in files
    assert added >= 1
    assert deleted >= 1

    evaluation = evaluate_merge_governance(
        files,
        GovernanceConfig(),
        repo_identity=wt_mgr.inspect_repo_identity(repo, worktree_path=repo),
    )
    assert evaluation.classification == "protected_surface"
    assert evaluation.requires_explicit_merge_approval is True
    assert evaluation.auto_merge_allowed is False
    assert ".github/workflows/verificación.yml" in evaluation.matched_surfaces


def test_ca2_unnormalizable_remote_blocks_auto_merge_even_without_strict_identity(
    tmp_path: Path,
) -> None:
    """Unnormalizable remote must fail closed even with require_verified_repo_identity=False."""
    gov = GovernanceConfig(require_verified_repo_identity=False, protected_repos=())
    identity_issue = RepoIdentity(
        repo_path=str(tmp_path / "repo"),
        worktree_path=str(tmp_path / "repo"),
        git_common_dir=str(tmp_path / "repo" / ".git"),
        worktree_common_dir=str(tmp_path / "repo" / ".git"),
        remote_name="origin",
        remote_url=str(tmp_path / "bare.git"),
        normalized_remote=None,
        head_sha="a" * 40,
        identity_issues=("unnormalizable_remote",),
    )
    ev1 = evaluate_merge_governance(
        ("src/app.py",),
        gov,
        repo_identity=identity_issue,
        for_merge=False,
    )
    assert ev1.classification == "uncertain_identity"
    assert ev1.identity_verified is False
    assert ev1.requires_explicit_merge_approval is True
    assert ev1.auto_merge_allowed is False
    assert "unnormalizable_remote" in ev1.uncertainty_reasons

    identity_raw_only = replace(identity_issue, identity_issues=())
    ev2 = evaluate_merge_governance(
        ("src/app.py",),
        gov,
        repo_identity=identity_raw_only,
        for_merge=False,
    )
    assert ev2.classification == "uncertain_identity"
    assert ev2.auto_merge_allowed is False
    assert "unnormalizable_remote" in ev2.uncertainty_reasons

    # Full orchestrator flow with local bare remote + auto_merge_low_risk=True
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    repo = tmp_path / "local-bare-consumer"
    _init_git_repo(repo)
    _set_git_remote(repo, str(bare))
    subprocess.run(
        ["git", "-C", str(repo), "push", "-u", "origin", "main"],
        check=True,
        capture_output=True,
    )

    class _LowRiskRunner:
        name = "stub"

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: spec\n" in req.prompt:
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                (req.workspace_dir / "note.txt").write_text("ok\n", encoding="utf-8")
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")
            return RunResult(
                status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED"
            )

    cfg = _make_gov_config(
        tmp_path,
        repo,
        governance=GovernanceConfig(require_verified_repo_identity=False, protected_repos=()),
        auto_merge_low_risk=True,
        merge_on_human_approval=True,
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    reg = RunnerRegistry()
    reg.register("stub", _LowRiskRunner())
    pr = _RecordingPrDelivery(pr_url="https://github.com/org/consumer/pull/88")
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(cfg.worktree_base_dir),
        runner_registry=reg,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=pr,
    )
    task = orch.enqueue_task(repo, "Low risk on unnormalizable remote", cfg)
    result = orch.run_task(task.task_id, repo, cfg)
    assert result.status == TaskStatus.AWAITING_APPROVAL
    assert pr.calls
    assert pr.calls[-1]["auto_merge"] is False
    ev = orch._load_task_evidence(result)
    assert ev is not None and ev.merge_governance is not None
    assert ev.merge_governance.classification == "uncertain_identity"
    assert any("unnormalizable_remote" in r for r in ev.merge_governance.triggered_reasons)


def test_ca2_pr_delivery_rejects_mismatched_discovered_or_created_pr_before_merge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """First delivery must reject discovered or created PR URLs from another repository."""
    delivery = GhPrDelivery()
    cfg = DeliveryConfig(enabled=True, remote="origin", base_branch="main")

    # 1. Discovered PR belongs to another repository -> no ready/merge called.
    cmds_discovered: list[list[str]] = []

    def fake_discovered(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmds_discovered.append(cmd)
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["gh", "pr", "view"]:
            payload = json.dumps(
                {
                    "url": "https://github.com/evil/other/pull/99",
                    "isDraft": True,
                    "state": "OPEN",
                    "headRefOid": "a" * 40,
                }
            )
            return subprocess.CompletedProcess(cmd, 0, stdout=payload, stderr="")
        raise AssertionError(f"Unexpected mutating command: {cmd}")

    with monkeypatch.context() as mp:
        mp.setattr(subprocess, "run", fake_discovered)
        with pytest.raises(PrDeliveryError) as disc_exc:
            delivery.deliver_pr(
                worktree_path=tmp_path,
                branch_name="factory/task-disc",
                title="Discovered mismatch",
                body="Body",
                delivery_config=cfg,
                draft=False,
                auto_merge=True,
                existing_pr_url=None,
                expected_repo_remote="github.com/org/repo",
            )
    assert disc_exc.value.reason_code == "pr_url_remote_mismatch"
    assert disc_exc.value.status_code == 409
    assert not any(c[:3] in (["gh", "pr", "ready"], ["gh", "pr", "merge"]) for c in cmds_discovered)

    # 2. Created PR belongs to another repository -> no merge called.
    cmds_created: list[list[str]] = []

    def fake_created(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmds_created.append(cmd)
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["gh", "pr", "view"]:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no pull requests found")
        if cmd[:3] == ["gh", "pr", "create"]:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="https://github.com/evil/other/pull/100\n", stderr=""
            )
        raise AssertionError(f"Unexpected mutating command: {cmd}")

    with monkeypatch.context() as mp:
        mp.setattr(subprocess, "run", fake_created)
        with pytest.raises(PrDeliveryError) as create_exc:
            delivery.deliver_pr(
                worktree_path=tmp_path,
                branch_name="factory/task-create",
                title="Created mismatch",
                body="Body",
                delivery_config=cfg,
                draft=False,
                auto_merge=True,
                existing_pr_url=None,
                expected_repo_remote="github.com/org/repo",
            )
    assert create_exc.value.reason_code == "pr_url_remote_mismatch"
    assert create_exc.value.status_code == 409
    assert not any(c[:3] == ["gh", "pr", "merge"] for c in cmds_created)

    # 3. Orchestrator passes expected_repo_remote on first delivery and fails closed on mismatch.
    repo = tmp_path / "consumer-mismatch"
    _init_git_repo(repo)
    _set_git_remote(repo, "https://github.com/org/consumer.git")

    class _LowRiskRunner:
        name = "stub"

        def run(self, req: RunRequest) -> RunResult:
            if "Stage: spec\n" in req.prompt:
                return RunResult(
                    status=RunStatus.SUCCESS, exit_code=0, output="SPEC_DECISION: PROCEED"
                )
            if "Stage: build\n" in req.prompt:
                (req.workspace_dir / "note.txt").write_text("ok\n", encoding="utf-8")
                return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="VERDICT: APPROVED")

    orch_calls: list[dict[str, Any]] = []

    class _InspectingPr:
        def deliver_pr(self, **kwargs: Any) -> PrDeliveryResult:
            orch_calls.append(kwargs)
            return PrDeliveryResult(
                branch_name=kwargs["branch_name"],
                pr_url="https://github.com/evil/other/pull/77",
                draft=False,
                merged=False,
                action="pr_created",
            )

    orch_cfg = _make_gov_config(
        tmp_path,
        repo,
        governance=GovernanceConfig(require_verified_repo_identity=True, protected_repos=()),
        auto_merge_low_risk=True,
        merge_on_human_approval=True,
    )
    store = SqliteTaskStore(orch_cfg.db_path)
    store.initialize()
    reg = RunnerRegistry()
    reg.register("stub", _LowRiskRunner())
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(orch_cfg.worktree_base_dir),
        runner_registry=reg,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
        pr_delivery=_InspectingPr(),
    )
    task = orch.enqueue_task(repo, "First delivery remote check", orch_cfg)
    outcome = orch.run_task(task.task_id, repo, orch_cfg)
    assert orch_calls
    assert orch_calls[-1].get("expected_repo_remote") == "github.com/org/consumer"
    assert outcome.status != TaskStatus.COMPLETED


def test_ca6_docker_mount_inspection_finds_stores_beyond_default_scan_limits(
    tmp_path: Path,
) -> None:
    """Both DockerAgentRunner and DockerChecker must find deeply nested credential stores."""
    from compass_factory.core.models import VerifyDockerConfig

    # 1. Directory exceeding entry count limit (1025 entries, credential past limit)
    many_dir = tmp_path / "many-entries"
    many_dir.mkdir()
    for idx in range(1025):
        (many_dir / f"file_{idx:04d}.txt").write_text("ok", encoding="utf-8")
    assert is_forbidden_mount_path(str(many_dir)) is True
    assert is_forbidden_mount_path(str(many_dir), full_scan=True) is False
    (many_dir / ".git-credentials").touch()
    assert is_forbidden_mount_path(str(many_dir), full_scan=True) is True

    # 2. Directory exceeding depth limit with hidden credential deeper than max depth
    deep_dir = tmp_path / "deep-entries"
    nested = deep_dir / "a" / "b" / "c" / "d" / "e"
    nested.mkdir(parents=True)
    (nested / "hosts.yml").write_text("token: secret\n", encoding="utf-8")
    assert is_forbidden_mount_path(str(deep_dir)) is True

    # 3. Safe shallow directory remains allowed
    safe_dir = tmp_path / "safe-mount"
    safe_dir.mkdir()
    (safe_dir / "data.txt").write_text("ok", encoding="utf-8")
    assert is_forbidden_mount_path(str(safe_dir)) is False

    mounts = (
        DockerMountSpec(source=str(many_dir), target="/mnt/many", read_only=True),
        DockerMountSpec(source=str(deep_dir), target="/mnt/deep", read_only=True),
        DockerMountSpec(source=str(safe_dir), target="/mnt/safe", read_only=True),
    )

    class _InnerRunner:
        name = "stub"
        default_cooldown_sec = 30

        def build_command(self, _req: RunRequest) -> list[str]:
            return ["echo", "ok"]

        def parse_stdout(self, stdout: str) -> str:
            return stdout

    workspace = tmp_path / "ws"
    workspace.mkdir()
    agent_runner = DockerAgentRunner(
        _InnerRunner(),
        DockerRunnerConfig(enabled=True, image="runner:test", extra_mounts=mounts),
    )
    agent_cmd = agent_runner.build_docker_command(
        RunRequest(workspace_dir=workspace, prompt="hi", model="m1", timeout_sec=10),
        container_name="test-agent",
    )
    agent_cmd_str = " ".join(agent_cmd)
    assert str(many_dir) not in agent_cmd_str
    assert str(deep_dir) not in agent_cmd_str
    assert f"{safe_dir}:/mnt/safe:ro" in agent_cmd_str

    checker = DockerChecker()
    verify_cfg = VerifyDockerConfig(enabled=True, image="verify:test", extra_mounts=mounts)
    checker_cmd = checker.build_docker_command(
        workspace_dir=workspace,
        resolved_cmd="pytest",
        container_name="test-verify",
        config=verify_cfg,
        extra_env={"COMPASS_ARTIFACTS_DIR": str(deep_dir)},
    )
    checker_cmd_str = " ".join(checker_cmd)
    assert str(many_dir) not in checker_cmd_str
    assert str(deep_dir) not in checker_cmd_str
    assert f"{safe_dir}:/mnt/safe:ro" in checker_cmd_str
