"""TDD integration tests for PrDeliveryPort wiring inside SddPipelineOrchestrator."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from order_contract_support import confirmed

from compass_factory.adapters.gh_pr_delivery import PrDeliveryError
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.subprocess_checker import SubprocessChecker
from compass_factory.core.models import (
    DeliveryConfig,
    FactoryConfig,
    GitSyncConfig,
    NotificationEvent,
    PipelineStageConfig,
    PrDeliveryResult,
    RiskPolicyConfig,
    RoleRoutingConfig,
    RunRequest,
    RunResult,
    RunStatus,
    StageKind,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry


class FakeAgentRunner:
    def __init__(self, name: str, handler: Callable[[RunRequest, int], RunResult]) -> None:
        self.name = name
        self._handler = handler
        self.calls: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.calls.append(request)
        return self._handler(request, len(self.calls))


class FakeNotifier:
    def __init__(self) -> None:
        self.events: list[NotificationEvent] = []

    def notify(self, event: NotificationEvent) -> None:
        self.events.append(event)


class FakePrDelivery:
    def __init__(
        self,
        *,
        pr_url: str = "https://github.com/org/repo/pull/101",
        fail_with: str | None = None,
    ) -> None:
        self.pr_url = pr_url
        self.fail_with = fail_with
        self.calls: list[dict[str, Any]] = []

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
        merge_authorization: Any = None,
        require_explicit_merge_authorization: bool = False,
        **_governance: object,
    ) -> PrDeliveryResult:
        _ = (merge_authorization, require_explicit_merge_authorization)
        self.calls.append(
            {
                "worktree_path": worktree_path,
                "branch_name": branch_name,
                "title": title,
                "body": body,
                "delivery_config": delivery_config,
                "draft": draft,
                "auto_merge": auto_merge,
                "existing_pr_url": existing_pr_url,
            }
        )
        if self.fail_with is not None:
            raise PrDeliveryError(self.fail_with)
        action = "draft_created" if draft else ("pr_merged" if auto_merge else "pr_ready")
        return PrDeliveryResult(
            branch_name=branch_name,
            pr_url=self.pr_url,
            draft=draft,
            merged=auto_merge and not draft,
            action=action,
        )


def _init_git_repo(repo_path: Path) -> None:
    repo_path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"], cwd=repo_path, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "remote", "add", "origin", "https://github.com/org/repo.git"],
        cwd=repo_path,
        check=True,
    )
    (repo_path / "AGENTS.md").write_text("# Policy\n", encoding="utf-8")
    (repo_path / "app.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    (repo_path / "test_app.py").write_text(
        "from app import add\n\ndef test_add() -> None:\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"], cwd=repo_path, check=True, capture_output=True
    )


def _make_config(
    tmp_path: Path,
    *,
    delivery: DeliveryConfig,
    auto_merge_low_risk: bool = False,
) -> FactoryConfig:
    stages = (
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
        PipelineStageConfig(id="risk_gate", kind=StageKind.GATE),
    )
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            worktree_setup_cmd="N/A",
            test_cmd=f'"{sys.executable}" -m pytest -q',
            lint_cmd="N/A",
            e2e_cmd="N/A",
        ),
        roles={"builder": RoleRoutingConfig(runner="fake-builder", model="model-b")},
        stages=stages,
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=auto_merge_low_risk),
        delivery=delivery,
        git_sync=GitSyncConfig(fetch_before_worktree=False, merge_before_push=False),
    )


def _build_orchestrator(
    tmp_path: Path,
    *,
    touch_protected: bool = False,
    pr_delivery: FakePrDelivery | None = None,
) -> tuple[SddPipelineOrchestrator, SqliteTaskStore, FakeNotifier]:
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()

    def build_handler(req: RunRequest, _attempt: int) -> RunResult:
        target = "AGENTS.md" if touch_protected else "feature.py"
        (req.workspace_dir / target).write_text("# modified\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    registry = RunnerRegistry()
    registry.register("fake-builder", FakeAgentRunner("fake-builder", build_handler))
    notifier = FakeNotifier()
    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(tmp_path / "worktrees"),
        runner_registry=registry,
        checker=SubprocessChecker(),
        notifier=notifier,
        pr_delivery=pr_delivery,
    )
    return orch, store, notifier


def test_delivery_disabled_never_calls_pr_delivery(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    pr_delivery = FakePrDelivery()
    orch, _store, _notifier = _build_orchestrator(
        tmp_path, touch_protected=False, pr_delivery=pr_delivery
    )
    cfg = _make_config(tmp_path, delivery=DeliveryConfig(enabled=False))

    task = orch.enqueue_task(repo, "No PR delivery", cfg, task_id="t-off")
    done = orch.run_task(task.task_id, repo, cfg)

    assert done.status == TaskStatus.COMPLETED
    assert done.pr_url is None
    assert pr_delivery.calls == []


def test_high_risk_creates_draft_pr_and_approve_promotes_to_ready(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    pr_delivery = FakePrDelivery(pr_url="https://github.com/org/repo/pull/301")
    orch, store, notifier = _build_orchestrator(
        tmp_path, touch_protected=True, pr_delivery=pr_delivery
    )
    cfg = _make_config(
        tmp_path,
        delivery=DeliveryConfig(enabled=True, draft_on_high_risk=True),
        auto_merge_low_risk=True,
    )

    queued = orch.enqueue_task(repo, "Touch AGENTS.md", cfg, task_id="t-high")
    awaiting = orch.run_task(queued.task_id, repo, cfg)

    assert awaiting.status == TaskStatus.AWAITING_APPROVAL
    assert awaiting.pr_url == "https://github.com/org/repo/pull/301"
    assert len(pr_delivery.calls) == 1
    assert pr_delivery.calls[0]["draft"] is True
    assert pr_delivery.calls[0]["auto_merge"] is False
    assert pr_delivery.calls[0]["existing_pr_url"] is None

    awaiting_events = [e for e in notifier.events if e.event_type == "task_awaiting_approval"]
    assert len(awaiting_events) == 1
    assert awaiting_events[0].pr_url == "https://github.com/org/repo/pull/301"

    # Now human approves: must promote existing draft PR (draft=False, auto_merge=False)
    completed = orch.approve_task(awaiting.task_id, "LGTM", config=cfg)
    assert completed.status == TaskStatus.COMPLETED
    assert completed.pr_url == "https://github.com/org/repo/pull/301"
    assert len(pr_delivery.calls) == 2
    assert pr_delivery.calls[1]["draft"] is False
    assert pr_delivery.calls[1]["auto_merge"] is False
    assert pr_delivery.calls[1]["existing_pr_url"] == "https://github.com/org/repo/pull/301"

    pr_steps = [s for s in store.list_step_runs(awaiting.task_id) if s.runner == "pr_delivery"]
    assert len(pr_steps) == 2
    assert all(s.status == "success" for s in pr_steps)


def test_high_risk_pr_error_preserves_awaiting_approval_and_approve_retry(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    pr_delivery = FakePrDelivery(fail_with="network timeout")
    orch, store, notifier = _build_orchestrator(
        tmp_path, touch_protected=True, pr_delivery=pr_delivery
    )
    cfg = _make_config(tmp_path, delivery=DeliveryConfig(enabled=True, draft_on_high_risk=True))

    queued = orch.enqueue_task(repo, "Touch AGENTS.md", cfg, task_id="t-high-err")
    awaiting = orch.run_task(queued.task_id, repo, cfg)

    assert awaiting.status == TaskStatus.AWAITING_APPROVAL
    assert awaiting.pr_url is None
    awaiting_evt = [e for e in notifier.events if e.event_type == "task_awaiting_approval"][0]
    assert "network timeout" in awaiting_evt.message

    # Approve while pr_delivery still fails -> raises PrDeliveryError and stays AWAITING_APPROVAL
    with pytest.raises(PrDeliveryError, match="network timeout"):
        orch.approve_task(awaiting.task_id, config=cfg)

    still_awaiting = store.get_task(awaiting.task_id)
    assert still_awaiting is not None
    assert still_awaiting.status == TaskStatus.AWAITING_APPROVAL

    # Fix transport and retry approval -> succeeds and transitions to COMPLETED
    pr_delivery.fail_with = None
    pr_delivery.pr_url = "https://github.com/org/repo/pull/302"
    completed = orch.approve_task(awaiting.task_id, config=cfg)
    assert completed.status == TaskStatus.COMPLETED
    assert completed.pr_url == "https://github.com/org/repo/pull/302"


@pytest.mark.parametrize("auto_merge_low_risk", [False, True])
def test_low_risk_delivery_respects_auto_merge_policy(
    tmp_path: Path,
    auto_merge_low_risk: bool,
) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    pr_delivery = FakePrDelivery(pr_url="https://github.com/org/repo/pull/401")
    orch, _store, notifier = _build_orchestrator(
        tmp_path, touch_protected=False, pr_delivery=pr_delivery
    )
    cfg = _make_config(
        tmp_path,
        delivery=DeliveryConfig(enabled=True),
        auto_merge_low_risk=auto_merge_low_risk,
    )
    # An automatic merge needs a check that has really run.
    verify = PipelineStageConfig(id="verify", kind=StageKind.COMMAND, commands=("test_cmd",))
    cfg = replace(
        cfg,
        stages=(cfg.stages[0], verify, cfg.stages[1]),
        commands=replace(cfg.commands, test_cmd=f'"{sys.executable}" -B -c "import feature"'),
    )

    queued = orch.enqueue_task(
        repo,
        "Safe feature",
        cfg,
        task_id=f"t-low-{auto_merge_low_risk}",
        **confirmed("Safe feature", cfg),
    )
    completed = orch.run_task(queued.task_id, repo, cfg)

    assert completed.status == TaskStatus.COMPLETED
    assert completed.pr_url == "https://github.com/org/repo/pull/401"
    assert len(pr_delivery.calls) == 1
    assert pr_delivery.calls[0]["draft"] is False
    assert pr_delivery.calls[0]["auto_merge"] is auto_merge_low_risk

    done_events = [e for e in notifier.events if e.event_type == "task_completed"]
    assert len(done_events) == 1
    assert done_events[0].pr_url == "https://github.com/org/repo/pull/401"


def test_low_risk_pr_delivery_failure_marks_task_failed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    pr_delivery = FakePrDelivery(fail_with="gh auth missing")
    orch, store, notifier = _build_orchestrator(
        tmp_path, touch_protected=False, pr_delivery=pr_delivery
    )
    cfg = _make_config(tmp_path, delivery=DeliveryConfig(enabled=True), auto_merge_low_risk=False)

    queued = orch.enqueue_task(repo, "Safe feature", cfg, task_id="t-low-fail")
    failed = orch.run_task(queued.task_id, repo, cfg)

    assert failed.status == TaskStatus.FAILED
    assert "gh auth missing" in (failed.error or "")
    failed_events = [e for e in notifier.events if e.event_type == "task_failed"]
    assert len(failed_events) == 1
    pr_steps = [s for s in store.list_step_runs("t-low-fail") if s.runner == "pr_delivery"]
    assert len(pr_steps) == 1
    assert pr_steps[0].status == "failure"
