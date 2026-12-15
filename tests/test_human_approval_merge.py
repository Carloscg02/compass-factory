"""Tests for Spec 26: PR merge upon explicit human approval and eager backlog sync."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from compass_factory.adapters.config_loader import CascadeConfigLoader, load_factory_config
from compass_factory.adapters.gh_pr_delivery import GhPrDelivery
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.local_artifact_store import LocalArtifactStore
from compass_factory.adapters.local_live_log import JsonlLiveLogSink
from compass_factory.adapters.notifiers import TelegramNotifier
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.adapters.web_api import WebAppContext, create_web_app
from compass_factory.adapters.workflow_loader import FileWorkflowLoader
from compass_factory.cli import app as cli_app
from compass_factory.core.backlog import BacklogService
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.models import (
    BacklogItemKind,
    BacklogItemStatus,
    BacklogPriority,
    DeliveryConfig,
    FactoryConfig,
    NotificationEvent,
    PrDeliveryResult,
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
    def __init__(self, *, action: str = "pr_merged", merged: bool = True) -> None:
        self.calls: list[dict[str, Any]] = []
        self._action = action
        self._merged = merged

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
    ) -> PrDeliveryResult:
        self.calls.append(
            {
                "worktree_path": worktree_path,
                "branch_name": branch_name,
                "title": title,
                "draft": draft,
                "auto_merge": auto_merge,
                "existing_pr_url": existing_pr_url,
            }
        )
        return PrDeliveryResult(
            branch_name=branch_name,
            pr_url=existing_pr_url or "https://example.invalid/org/repo/pull/99",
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

