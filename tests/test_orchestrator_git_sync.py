"""TDD integration tests for Spec 09 Git sync orchestration in SddPipelineOrchestrator."""

from __future__ import annotations

import inspect
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from compass_factory.adapters.gh_pr_delivery import PrDeliveryError
from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.models import (
    CommandCheckResult,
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
    StageCheckReport,
    StageKind,
    TaskStatus,
    TimeoutConfig,
    VerificationCommands,
)
from compass_factory.core.orchestrator import SddPipelineOrchestrator
from compass_factory.core.registry import RunnerRegistry
from compass_factory.core.worker import FactoryWorker


class FakeAgentRunner:
    def __init__(self, name: str, handler: Callable[[RunRequest, int], RunResult]) -> None:
        self.name = name
        self._handler = handler
        self.calls: list[RunRequest] = []

    def run(self, request: RunRequest) -> RunResult:
        self.calls.append(request)
        return self._handler(request, len(self.calls))


class FakeChecker:
    def __init__(self, passed: bool = True, fail_summary: str | None = None) -> None:
        self.passed = passed
        self.fail_summary = fail_summary
        self.calls: list[tuple[Path, tuple[str, ...]]] = []

    def run_commands(
        self,
        workspace_dir: Path,
        commands: tuple[str, ...],
        command_config: VerificationCommands,
        timeout_sec: int = 300,
    ) -> StageCheckReport:
        self.calls.append((workspace_dir, commands))
        return StageCheckReport(
            passed=self.passed,
            results=(
                CommandCheckResult(
                    command=" ".join(commands) or "test",
                    exit_code=0 if self.passed else 1,
                    stdout="ok" if self.passed else "",
                    stderr="" if self.passed else (self.fail_summary or "check failed"),
                    duration_sec=0.01,
                    passed=self.passed,
                ),
            ),
            failure_summary=None if self.passed else (self.fail_summary or "check failed"),
        )


class _NormalizedRemoteWorktreeManager(GitWorktreeManager):
    """GitWorktreeManager whose local bare origin is represented as github.com/org/repo."""

    def inspect_repo_identity(self, repo_path: Path, **kwargs: Any) -> Any:
        identity = super().inspect_repo_identity(repo_path, **kwargs)
        issues = tuple(i for i in identity.identity_issues if i != "unnormalizable_remote")
        return replace(
            identity,
            remote_url="https://github.com/org/repo.git",
            normalized_remote="github.com/org/repo",
            identity_issues=issues,
        )


class FakePrDelivery:
    def __init__(self) -> None:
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
                "draft": draft,
                "auto_merge": auto_merge,
            }
        )
        return PrDeliveryResult(
            branch_name=branch_name,
            pr_url="https://github.com/org/repo/pull/77",
            draft=draft,
            merged=auto_merge and not draft,
            action="draft_created" if draft else "pr_ready",
        )


class FakeNotifier:
    def __init__(self) -> None:
        self.events: list[NotificationEvent] = []

    def notify(self, event: NotificationEvent) -> None:
        self.events.append(event)


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_bare_and_clones(tmp_path: Path) -> tuple[Path, Path, Path]:
    bare = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(bare)],
        check=True,
        capture_output=True,
    )
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init", "-b", "main")
    _git(seed, "config", "user.name", "Seed")
    _git(seed, "config", "user.email", "seed@example.com")
    (seed / "shared.txt").write_text("base\n", encoding="utf-8")
    _git(seed, "add", "shared.txt")
    _git(seed, "commit", "-m", "Initial")
    _git(seed, "remote", "add", "origin", str(bare))
    _git(seed, "push", "-u", "origin", "main")

    local = tmp_path / "local"
    subprocess.run(["git", "clone", str(bare), str(local)], check=True, capture_output=True)
    _git(local, "config", "user.name", "Local")
    _git(local, "config", "user.email", "local@example.com")

    contrib = tmp_path / "contrib"
    subprocess.run(["git", "clone", str(bare), str(contrib)], check=True, capture_output=True)
    _git(contrib, "config", "user.name", "Contrib")
    _git(contrib, "config", "user.email", "contrib@example.com")
    return bare, local, contrib


def _make_config(
    tmp_path: Path,
    *,
    delivery_enabled: bool = True,
    git_sync: GitSyncConfig | None = None,
    with_risk_gate: bool = False,
) -> FactoryConfig:
    stages: list[PipelineStageConfig] = [
        PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
        PipelineStageConfig(id="verify", kind=StageKind.COMMAND, commands=("test_cmd",)),
    ]
    if with_risk_gate:
        stages.append(PipelineStageConfig(id="risk_gate", kind=StageKind.GATE))
    return FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(worktree_setup_cmd="N/A", test_cmd="true", lint_cmd="true"),
        roles={"builder": RoleRoutingConfig(runner="agy", model="fast")},
        stages=tuple(stages),
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(auto_merge_low_risk=False, max_diff_lines=500),
        delivery=DeliveryConfig(enabled=delivery_enabled, remote="origin", base_branch="main"),
        git_sync=git_sync or GitSyncConfig(),
    )


def test_base_ref_defaults_to_none_across_orchestrator_and_worker() -> None:
    sig_run = inspect.signature(SddPipelineOrchestrator.run_task)
    assert sig_run.parameters["base_ref"].default is None
    sig_next = inspect.signature(SddPipelineOrchestrator.run_next_from_queue)
    assert sig_next.parameters["base_ref"].default is None
    sig_once = inspect.signature(FactoryWorker.run_once)
    assert sig_once.parameters["base_ref"].default is None
    sig_loop = inspect.signature(FactoryWorker.run_loop)
    assert sig_loop.parameters["base_ref"].default is None


def test_new_task_branches_from_updated_origin_main_and_merges_cleanly_before_push(
    tmp_path: Path,
) -> None:
    _, local, contrib = _init_bare_and_clones(tmp_path)

    # Upstream advances before task starts; local HEAD is stale!
    (contrib / "upstream_pre.txt").write_text("from upstream before task\n", encoding="utf-8")
    _git(contrib, "add", "upstream_pre.txt")
    _git(contrib, "commit", "-m", "Pre-task upstream")
    _git(contrib, "push", "origin", "main")
    pre_sha = _git(contrib, "rev-parse", "HEAD")

    cfg = _make_config(tmp_path, delivery_enabled=True)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wt_mgr = _NormalizedRemoteWorktreeManager(cfg.worktree_base_dir)
    checker = FakeChecker(passed=True)
    pr_delivery = FakePrDelivery()

    def build_handler(req: RunRequest, _call: int) -> RunResult:
        # Must already have upstream_pre.txt because base_ref auto-resolved origin/main!
        assert (req.workspace_dir / "upstream_pre.txt").is_file()
        (req.workspace_dir / "feature.txt").write_text("feature code\n", encoding="utf-8")
        # Now upstream advances AGAIN while build is running (non-conflicting file)
        (contrib / "upstream_mid.txt").write_text("mid-build upstream\n", encoding="utf-8")
        _git(contrib, "add", "upstream_mid.txt")
        _git(contrib, "commit", "-m", "Mid-build upstream")
        _git(contrib, "push", "origin", "main")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built", runner="agy")

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", build_handler))
    orch = SddPipelineOrchestrator(store, wt_mgr, registry, checker, pr_delivery=pr_delivery)

    task = orch.enqueue_task(local, "Clean sync task", cfg, task_id="task-sync-clean")
    done = orch.run_task(task.task_id, local, cfg)
    assert done.status == TaskStatus.COMPLETED
    assert len(pr_delivery.calls) == 1
    assert done.worktree_path is not None
    wt_path = Path(done.worktree_path)
    assert (wt_path / "upstream_mid.txt").is_file()
    # Parent of feature branch started from pre_sha
    merge_base = _git(wt_path, "merge-base", "HEAD", pre_sha)
    assert merge_base == pre_sha

    steps = store.list_step_runs(task.task_id)
    sync_steps = [s for s in steps if s.stage_id == "git_sync"]
    assert len(sync_steps) == 1
    assert sync_steps[0].status == "success"
    assert sync_steps[0].runner == "git_sync"


def test_conflict_resolved_by_role_and_verified_by_command_stage_before_push(
    tmp_path: Path,
) -> None:
    _, local, contrib = _init_bare_and_clones(tmp_path)
    cfg = _make_config(
        tmp_path,
        delivery_enabled=True,
        git_sync=GitSyncConfig(max_conflict_resolve_attempts=2, conflict_resolver_role="builder"),
    )
    conditional_verify = replace(
        cfg.stages[1], commands=("test_cmd", "compass check"), require_compass_brain=True
    )
    cfg = replace(cfg, stages=(cfg.stages[0], conditional_verify))
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wt_mgr = _NormalizedRemoteWorktreeManager(cfg.worktree_base_dir)
    checker = FakeChecker(passed=True)
    pr_delivery = FakePrDelivery()

    def handler(req: RunRequest, call_num: int) -> RunResult:
        if call_num == 1:
            # Normal build modifies shared.txt
            (req.workspace_dir / "shared.txt").write_text("task change\n", encoding="utf-8")
            # Upstream modifies shared.txt differently
            (contrib / "shared.txt").write_text("upstream change\n", encoding="utf-8")
            _git(contrib, "add", "shared.txt")
            _git(contrib, "commit", "-m", "Conflicting upstream")
            _git(contrib, "push", "origin", "main")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built", runner="agy")
        # Conflict resolver turn: resolve shared.txt and stage
        assert "shared.txt" in req.prompt
        (req.workspace_dir / "shared.txt").write_text("task + upstream\n", encoding="utf-8")
        _git(req.workspace_dir, "add", "shared.txt")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="resolved", runner="agy")

    registry = RunnerRegistry()
    runner = FakeAgentRunner("agy", handler)
    registry.register("agy", runner)
    orch = SddPipelineOrchestrator(store, wt_mgr, registry, checker, pr_delivery=pr_delivery)

    task = orch.enqueue_task(local, "Resolve conflict", cfg, task_id="task-resolve")
    done = orch.run_task(task.task_id, local, cfg)
    assert done.status == TaskStatus.COMPLETED
    assert len(runner.calls) == 2
    assert len(checker.calls) == 2  # once in verify stage, once after conflict resolution!
    assert [commands for _, commands in checker.calls] == [("test_cmd",), ("test_cmd",)]
    assert len(pr_delivery.calls) == 1
    assert any(
        s.stage_id == "git_sync" and s.status == "success"
        for s in store.list_step_runs(task.task_id)
    )


def test_conflict_zero_attempts_or_check_failure_aborts_merge_without_push(
    tmp_path: Path,
) -> None:
    _, local, contrib = _init_bare_and_clones(tmp_path)
    cfg = _make_config(
        tmp_path,
        delivery_enabled=True,
        git_sync=GitSyncConfig(max_conflict_resolve_attempts=0),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wt_mgr = _NormalizedRemoteWorktreeManager(cfg.worktree_base_dir)
    checker = FakeChecker(passed=True)
    pr_delivery = FakePrDelivery()

    def handler(req: RunRequest, _call: int) -> RunResult:
        (req.workspace_dir / "shared.txt").write_text("task change\n", encoding="utf-8")
        (contrib / "shared.txt").write_text("upstream change\n", encoding="utf-8")
        _git(contrib, "add", "shared.txt")
        _git(contrib, "commit", "-m", "Conflicting upstream")
        _git(contrib, "push", "origin", "main")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built", runner="agy")

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", handler))
    orch = SddPipelineOrchestrator(store, wt_mgr, registry, checker, pr_delivery=pr_delivery)

    task = orch.enqueue_task(local, "Conflict no resolve", cfg, task_id="task-abort")
    failed = orch.run_task(task.task_id, local, cfg)
    assert failed.status == TaskStatus.FAILED
    assert len(pr_delivery.calls) == 0
    assert failed.worktree_path is not None
    wt_path = Path(failed.worktree_path)
    # MERGE_HEAD must be gone after abort_merge
    merge_head = subprocess.run(
        ["git", "rev-parse", "--verify", "MERGE_HEAD"],
        cwd=wt_path,
        capture_output=True,
    )
    assert merge_head.returncode != 0
    assert any(
        s.stage_id == "git_sync" and s.status == "failure"
        for s in store.list_step_runs(task.task_id)
    )


def test_conflict_resolver_cooldown_pauses_in_finalize_and_preserves_approval_in_approve_task(
    tmp_path: Path,
) -> None:
    _, local, contrib = _init_bare_and_clones(tmp_path)
    cfg = _make_config(
        tmp_path,
        delivery_enabled=True,
        git_sync=GitSyncConfig(max_conflict_resolve_attempts=1),
        with_risk_gate=True,
    )
    # Make shared.txt high-risk protected path so gate triggers AWAITING_APPROVAL
    cfg = FactoryConfig(
        db_path=cfg.db_path,
        worktree_base_dir=cfg.worktree_base_dir,
        brain_path=cfg.brain_path,
        commands=cfg.commands,
        roles=cfg.roles,
        stages=cfg.stages,
        timeouts=cfg.timeouts,
        risk_policy=RiskPolicyConfig(protected_paths=("shared.txt",), max_diff_lines=500),
        delivery=DeliveryConfig(
            enabled=True,
            remote="origin",
            base_branch="main",
            draft_on_high_risk=False,
        ),
        git_sync=cfg.git_sync,
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wt_mgr = _NormalizedRemoteWorktreeManager(cfg.worktree_base_dir)
    checker = FakeChecker(passed=True)
    pr_delivery = FakePrDelivery()
    notifier = FakeNotifier()

    def handler(req: RunRequest, call_num: int) -> RunResult:
        if call_num == 1:
            (req.workspace_dir / "shared.txt").write_text("task change\n", encoding="utf-8")
            (contrib / "shared.txt").write_text("upstream change\n", encoding="utf-8")
            _git(contrib, "add", "shared.txt")
            _git(contrib, "commit", "-m", "Conflicting upstream")
            _git(contrib, "push", "origin", "main")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built", runner="agy")
        return RunResult(
            status=RunStatus.COOLDOWN,
            exit_code=1,
            output="",
            retry_after_sec=60,
            error="429 rate limited",
            runner="agy",
        )

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", handler))
    orch = SddPipelineOrchestrator(
        store, wt_mgr, registry, checker, notifier=notifier, pr_delivery=pr_delivery
    )

    task = orch.enqueue_task(local, "High risk approval cooldown", cfg, task_id="task-approve-cd")
    awaiting = orch.run_task(task.task_id, local, cfg)
    assert awaiting.status == TaskStatus.AWAITING_APPROVAL

    # _sync_before_push(allow_cooldown_pause=False): cooldown raises PrDeliveryError
    with pytest.raises(PrDeliveryError):
        orch.approve_task(task.task_id, config=cfg)

    persisted = store.get_task(task.task_id)
    assert persisted is not None
    assert persisted.status == TaskStatus.AWAITING_APPROVAL
    assert len(pr_delivery.calls) == 0


def test_conflict_resolver_cooldown_in_finalize_pauses_task_and_auto_prune_removes_clean_worktree(
    tmp_path: Path,
) -> None:
    _, local, contrib = _init_bare_and_clones(tmp_path)
    cfg = _make_config(
        tmp_path,
        delivery_enabled=True,
        git_sync=GitSyncConfig(max_conflict_resolve_attempts=1, auto_prune_after_complete=True),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wt_mgr = _NormalizedRemoteWorktreeManager(cfg.worktree_base_dir)
    checker = FakeChecker(passed=True)
    pr_delivery = FakePrDelivery()
    notifier = FakeNotifier()

    state = {"cooldown_once": True}

    def handler(req: RunRequest, call_num: int) -> RunResult:
        if call_num == 1:
            (req.workspace_dir / "shared.txt").write_text("task change\n", encoding="utf-8")
            (contrib / "shared.txt").write_text("upstream change\n", encoding="utf-8")
            _git(contrib, "add", "shared.txt")
            _git(contrib, "commit", "-m", "Conflicting upstream")
            _git(contrib, "push", "origin", "main")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built", runner="agy")
        if state["cooldown_once"]:
            state["cooldown_once"] = False
            return RunResult(
                status=RunStatus.COOLDOWN,
                exit_code=1,
                output="",
                retry_after_sec=30,
                error="429 cooldown",
                runner="agy",
            )
        (req.workspace_dir / "shared.txt").write_text("resolved after cooldown\n", encoding="utf-8")
        _git(req.workspace_dir, "add", "shared.txt")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="resolved", runner="agy")

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", handler))
    orch = SddPipelineOrchestrator(
        store, wt_mgr, registry, checker, notifier=notifier, pr_delivery=pr_delivery
    )

    task = orch.enqueue_task(local, "Cooldown then auto prune", cfg, task_id="task-cd-prune")
    paused = orch.run_task(task.task_id, local, cfg)
    assert paused.status == TaskStatus.PAUSED_COOLDOWN
    assert len(pr_delivery.calls) == 0

    # On resume, verify runs again, then _finalize_completed resolves conflict & auto-prunes
    completed = orch.run_task(task.task_id, local, cfg)
    assert completed.status == TaskStatus.COMPLETED
    assert len(pr_delivery.calls) == 1
    assert completed.worktree_path is not None
    assert not Path(completed.worktree_path).exists()


def test_conflict_check_failure_aborts_merge_and_high_risk_gate_records_warning(
    tmp_path: Path,
) -> None:
    _, local, contrib = _init_bare_and_clones(tmp_path)
    cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(worktree_setup_cmd="N/A", test_cmd="true", lint_cmd="true"),
        roles={"builder": RoleRoutingConfig(runner="agy", model="fast")},
        stages=(
            PipelineStageConfig(id="build", kind=StageKind.AGENT, role="builder"),
            PipelineStageConfig(id="verify", kind=StageKind.COMMAND, commands=("test_cmd",)),
            PipelineStageConfig(id="risk_gate", kind=StageKind.GATE),
        ),
        timeouts=TimeoutConfig(agent_timeout_sec=30, command_timeout_sec=30),
        risk_policy=RiskPolicyConfig(protected_paths=("shared.txt",), max_diff_lines=500),
        delivery=DeliveryConfig(
            enabled=True,
            remote="origin",
            base_branch="main",
            draft_on_high_risk=True,
        ),
        git_sync=GitSyncConfig(max_conflict_resolve_attempts=1),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    wt_mgr = _NormalizedRemoteWorktreeManager(cfg.worktree_base_dir)
    pr_delivery = FakePrDelivery()
    notifier = FakeNotifier()

    class FlippingChecker(FakeChecker):
        def __init__(self) -> None:
            super().__init__(passed=True)

        def run_commands(
            self,
            workspace_dir: Path,
            commands: tuple[str, ...],
            command_config: VerificationCommands,
            timeout_sec: int = 300,
        ) -> StageCheckReport:
            res = super().run_commands(workspace_dir, commands, command_config, timeout_sec)
            # First call (verify stage) passes; second call (post-conflict) fails!
            if len(self.calls) >= 2:
                return StageCheckReport(
                    passed=False,
                    results=res.results,
                    failure_summary="post-conflict tests failed",
                )
            return res

    checker = FlippingChecker()

    def handler(req: RunRequest, call_num: int) -> RunResult:
        if call_num == 1:
            (req.workspace_dir / "shared.txt").write_text("task change\n", encoding="utf-8")
            (contrib / "shared.txt").write_text("upstream change\n", encoding="utf-8")
            _git(contrib, "add", "shared.txt")
            _git(contrib, "commit", "-m", "Conflicting upstream")
            _git(contrib, "push", "origin", "main")
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built", runner="agy")
        (req.workspace_dir / "shared.txt").write_text("resolved but bad tests\n", encoding="utf-8")
        _git(req.workspace_dir, "add", "shared.txt")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="resolved", runner="agy")

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", handler))
    orch = SddPipelineOrchestrator(
        store, wt_mgr, registry, checker, notifier=notifier, pr_delivery=pr_delivery
    )

    task = orch.enqueue_task(local, "High risk gate sync warning", cfg, task_id="task-gate-warn")
    awaiting = orch.run_task(task.task_id, local, cfg)
    assert awaiting.status == TaskStatus.AWAITING_APPROVAL
    assert len(pr_delivery.calls) == 0
    assert awaiting.worktree_path is not None
    merge_head = subprocess.run(
        ["git", "rev-parse", "--verify", "MERGE_HEAD"],
        cwd=Path(awaiting.worktree_path),
        capture_output=True,
    )
    assert merge_head.returncode != 0
    assert any(
        ev.event_type == "task_awaiting_approval" and "PR delivery warning:" in ev.message
        for ev in notifier.events
    )
    assert any(
        s.stage_id == "git_sync" and s.status == "failure"
        for s in store.list_step_runs(task.task_id)
    )


def test_explicit_head_remains_anchored_after_commit_and_delivery_retry(tmp_path: Path) -> None:
    _, local, _ = _init_bare_and_clones(tmp_path)
    base_sha = _git(local, "rev-parse", "HEAD")
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    manager = _NormalizedRemoteWorktreeManager(cfg.worktree_base_dir)

    class FlakyDelivery(FakePrDelivery):
        def deliver_pr(self, **kwargs: Any) -> PrDeliveryResult:
            if not self.calls:
                self.calls.append({})
                raise PrDeliveryError("temporary delivery failure")
            return super().deliver_pr(**kwargs)

    def build(req: RunRequest, _count: int) -> RunResult:
        (req.workspace_dir / "shared.txt").write_text("candidate change\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built", runner="agy")

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", build))
    delivery = FlakyDelivery()
    orch = SddPipelineOrchestrator(store, manager, registry, FakeChecker(), pr_delivery=delivery)
    task = orch.enqueue_task(local, "Retry delivery", cfg, task_id="task-head-anchor")
    failed = orch.run_task(task.task_id, local, cfg, base_ref="HEAD")
    assert failed.status == TaskStatus.FAILED
    assert failed.base_ref == base_sha
    assert failed.worktree_path is not None
    worktree = Path(failed.worktree_path)
    assert _git(worktree, "rev-parse", "HEAD") != base_sha
    cfg = replace(
        cfg,
        governance=replace(cfg.governance, protected_surfaces=("shared.txt",)),
        risk_policy=replace(cfg.risk_policy, auto_merge_low_risk=True),
    )
    orch.retry_task(task.task_id, target_stage="delivery", config=cfg)
    completed = orch.run_task(task.task_id, local, cfg)
    assert completed.status == TaskStatus.AWAITING_APPROVAL
    assert delivery.calls[-1]["auto_merge"] is False
    assert completed.base_ref == base_sha
    assert "shared.txt" in {
        item.path for item in manager.inspect_diff_details(worktree, base_ref=completed.base_ref)
    }


def test_legacy_symbolic_base_cannot_resume_after_commit(tmp_path: Path) -> None:
    import sqlite3

    _, local, _ = _init_bare_and_clones(tmp_path)
    cfg = _make_config(tmp_path)
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    manager = _NormalizedRemoteWorktreeManager(cfg.worktree_base_dir)

    class FailedDelivery(FakePrDelivery):
        def deliver_pr(self, **kwargs: Any) -> PrDeliveryResult:
            raise PrDeliveryError("temporary delivery failure")

    def build(req: RunRequest, _count: int) -> RunResult:
        (req.workspace_dir / "shared.txt").write_text("candidate change\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built", runner="agy")

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", build))
    orch = SddPipelineOrchestrator(
        store, manager, registry, FakeChecker(), pr_delivery=FailedDelivery()
    )
    task = orch.enqueue_task(local, "Legacy delivery", cfg, task_id="task-legacy-head")
    failed = orch.run_task(task.task_id, local, cfg, base_ref="HEAD")
    assert failed.status == TaskStatus.FAILED
    # Simulate a task persisted by the previous version.
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute("UPDATE tasks SET base_ref = 'HEAD' WHERE task_id = ?", (task.task_id,))
    orch.retry_task(task.task_id, target_stage="delivery", config=cfg)
    resumed = orch.run_task(task.task_id, local, cfg)
    assert resumed.status == TaskStatus.FAILED
    assert "SHA" in (resumed.error or "")


def test_legacy_symbolic_base_blocks_implicit_merge_on_approval(tmp_path: Path) -> None:
    import sqlite3

    _, local, _ = _init_bare_and_clones(tmp_path)
    cfg = _make_config(tmp_path, with_risk_gate=True)
    cfg = replace(
        cfg,
        risk_policy=RiskPolicyConfig(protected_paths=("shared.txt",), max_diff_lines=500),
        delivery=replace(cfg.delivery, merge_on_human_approval=True),
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    manager = _NormalizedRemoteWorktreeManager(cfg.worktree_base_dir)
    delivery = FakePrDelivery()

    def build(req: RunRequest, _count: int) -> RunResult:
        (req.workspace_dir / "shared.txt").write_text("candidate change\n", encoding="utf-8")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built", runner="agy")

    registry = RunnerRegistry()
    registry.register("agy", FakeAgentRunner("agy", build))
    orch = SddPipelineOrchestrator(store, manager, registry, FakeChecker(), pr_delivery=delivery)
    task = orch.enqueue_task(local, "Legacy approval", cfg, task_id="task-legacy-approval")
    awaiting = orch.run_task(task.task_id, local, cfg, base_ref="HEAD")
    assert awaiting.status == TaskStatus.AWAITING_APPROVAL
    assert awaiting.worktree_path
    wt = Path(awaiting.worktree_path)
    assert _git(wt, "rev-parse", "HEAD") != awaiting.base_ref
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute("UPDATE tasks SET base_ref = 'HEAD' WHERE task_id = ?", (task.task_id,))
    orch.approve_task(task.task_id, config=cfg)
    assert delivery.calls
    assert not any(call["auto_merge"] for call in delivery.calls)
