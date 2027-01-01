"""Call budgets across Discovery and pipeline runners."""

from dataclasses import replace
from pathlib import Path

import pytest
from test_discovery_service import (
    _build_orchestrator,
    _FakeDiscoveryRunner,
    _init_git_repo,
    _make_config,
)

from compass_factory.adapters.git_worktree import GitWorktreeManager
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.core.call_budget import BudgetStop
from compass_factory.core.discovery import DiscoveryService
from compass_factory.core.models import (
    BudgetConfig,
    RoleRoutingConfig,
    RunResult,
    RunStatus,
    TaskStatus,
)
from compass_factory.core.registry import RunnerRegistry


def test_discovery_does_not_spend_the_confirmed_task_budget(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = replace(
        _make_config(tmp_path), budget=BudgetConfig(max_order_calls=1, max_month_calls=10)
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    runner = _FakeDiscoveryRunner(
        "spec-runner",
        lambda req, _: RunResult(status=RunStatus.SUCCESS, exit_code=0, output="Ready"),
    )
    registry = RunnerRegistry()
    registry.register("spec-runner", runner)
    orch = _build_orchestrator(store, cfg, registry)
    service = DiscoveryService(store=store, orchestrator=orch, runner_registry=registry)
    session, _ = service.start_session(
        chat_id=1, repo_alias="demo", repo_path=repo, initial_idea="Add feature", config=cfg
    )
    with pytest.raises(BudgetStop, match="Presupuesto"):
        service.reply_session_by_id(session.session_id, "More details", cfg)
    _, task = service.confirm_session(session_id=session.session_id, config=cfg)
    result = orch.run_task(task.task_id, repo, cfg)
    assert result.status == TaskStatus.FAILED
    assert len(runner.calls) == 2
    assert result.current_stage == "build"
    assert result.error and "presupuesto" in result.error.lower()
    with pytest.raises(BudgetStop, match="Presupuesto"):
        service.ask_task_question(result, "What happened?", config=cfg)
    orch.retry_task(
        task.task_id,
        config=cfg,
        requested_by="web:operator",
        role_overrides={
            "spec_writer": RoleRoutingConfig(runner="spec-runner", model="other-model")
        },
    )
    retried = orch.run_task(task.task_id, repo, cfg)
    assert len(runner.calls) > 2
    assert not (retried.error and "presupuesto" in retried.error.lower())


def test_git_conflict_stops_delivery_when_budget_exhausted(tmp_path: Path) -> None:
    from test_orchestrator_git_sync import (
        FakeAgentRunner,
        FakeChecker,
        FakePrDelivery,
        _git,
        _init_bare_and_clones,
    )
    from test_orchestrator_git_sync import (
        _make_config as make_sync_config,
    )

    from compass_factory.core.orchestrator import SddPipelineOrchestrator

    _, local, contrib = _init_bare_and_clones(tmp_path)
    cfg = replace(
        make_sync_config(tmp_path), budget=BudgetConfig(max_order_calls=1, max_month_calls=10)
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()

    def build(req, _):
        (req.workspace_dir / "shared.txt").write_text("task change\n", encoding="utf-8")
        (contrib / "shared.txt").write_text("upstream change\n", encoding="utf-8")
        _git(contrib, "add", "shared.txt")
        _git(contrib, "commit", "-m", "Upstream")
        _git(contrib, "push", "origin", "main")
        return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="built")

    runner = FakeAgentRunner("agy", build)
    registry = RunnerRegistry()
    registry.register("agy", runner)
    delivery = FakePrDelivery()
    orch = SddPipelineOrchestrator(
        store,
        GitWorktreeManager(cfg.worktree_base_dir),
        registry,
        FakeChecker(),
        pr_delivery=delivery,
    )
    task = orch.enqueue_task(local, "Resolve conflict", cfg, task_id="budget-sync")
    result = orch.run_task(task.task_id, local, cfg)
    assert result.status == TaskStatus.FAILED
    assert result.error and "presupuesto" in result.error.lower()
    assert len(runner.calls) == 1
    assert not delivery.calls
    assert any(
        s.stage_id == "git_sync" and s.status == "paused"
        for s in store.list_step_runs(task.task_id)
    )


@pytest.mark.parametrize("fails", [True, False])
def test_fresh_discovery_has_its_own_calls_and_does_not_touch_tasks(tmp_path, fails):
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    cfg = replace(
        _make_config(tmp_path), budget=BudgetConfig(max_order_calls=1, max_month_calls=10)
    )
    store = SqliteTaskStore(cfg.db_path)
    store.initialize()
    runner = _FakeDiscoveryRunner(
        "spec-runner",
        lambda req, _: RunResult(
            status=RunStatus.ERROR if fails else RunStatus.SUCCESS,
            exit_code=int(fails),
            output="demo",
        ),
    )
    registry = RunnerRegistry()
    registry.register("spec-runner", runner)
    service = DiscoveryService(
        store=store,
        orchestrator=_build_orchestrator(store, cfg, registry),
        runner_registry=registry,
    )

    def start():
        return service.start_session(
            chat_id=1,
            repo_alias="demo",
            repo_path=repo,
            initial_idea="demo",
            config=cfg,
            backlog_item_id="bl-test",
        )

    if fails:
        with pytest.raises(RuntimeError, match="Discovery agent failed"):
            start()
    else:
        session, _ = start()
        service.discard_session(session.session_id)
    # Discovery keeps its own recorded account; it does not reset it or spend task calls.
    with pytest.raises(BudgetStop):
        start()
    assert len(runner.calls) == 1
