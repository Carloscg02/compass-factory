"""Spec 89: one per-task call limit, pause and continue from the web."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_review_breaker import Lab, finding, rejected

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.adapters.web_api import create_web_app
from compass_factory.core.fsm import InvalidStateTransitionError
from compass_factory.core.models import (
    BudgetConfig,
    StepRunInput,
    TaskStatus,
)

APPROVED = 'AUDIT_V1: {"blockers":[],"suggestions":[],"verified":[]}\nVERDICT: APPROVED'


def git_repo(path: Path) -> Path:
    path.mkdir()
    (path / "README.md").write_text("demo\n")
    for cmd in (
        ["init"],
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "Test"],
        ["add", "."],
        ["commit", "-m", "init"],
    ):
        subprocess.run(["git", *cmd], cwd=path, check=True, capture_output=True)
    return path


def test_single_task_limit_ignores_month_and_experiments(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    limits = BudgetConfig(
        max_order_calls=3,
        max_month_calls=1,
        experiment_calls=1,
        experiment=True,
    )
    for _ in range(3):
        store.reserve_call("task", limits)
    state = store.call_balance("task", limits)
    assert (state["used"], state["limit"], state["remaining"]) == (3, 3, 0)
    with pytest.raises(Exception, match="agotado"):
        store.reserve_call("task", limits)


def test_default_limit_is_ten_and_old_config_fields_load(tmp_path):
    assert BudgetConfig().max_order_calls == 10
    cfg_file = tmp_path / "trusted.yaml"
    cfg_file.write_text(
        "budget: {max_order_calls: 4, max_month_calls: 1, experiment_calls: 1, experiment: true}"
    )
    budget = CascadeConfigLoader().load(tmp_path, global_config_path=cfg_file).budget
    assert budget.max_order_calls == 4


def test_discovery_records_calls_without_spending_task_calls(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    limits = BudgetConfig(max_order_calls=3)
    session = store.create_discovery_session("disc", 1, "demo", "/demo", "Idea")
    store.reserve_call("disc", limits)
    store.create_task("task", "/demo", "Idea", origin_session=session)
    state = store.call_balance("task", limits)
    assert (state["used"], state["remaining"]) == (0, 3)
    assert store.call_balance("disc", limits)["used"] == 1


def test_web_settings_change_the_default_per_task_limit(tmp_path):
    from test_web_api import TEST_TOKEN, _build_web_context

    ctx, store, repo = _build_web_context(tmp_path)
    client = TestClient(create_web_app(ctx))
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    patched = client.patch(
        "/api/settings/budget", headers=headers, json={"max_order_calls": 7}
    )
    assert patched.status_code == 200
    assert patched.json()["max_order_calls"] == 7
    assert client.get("/api/meta", headers=headers).json()["budget"]["max_order_calls"] == 7
    made = client.post(
        "/api/tasks",
        headers=headers,
        json={"repo_alias": "alpha", "title": "Siete llamadas"},
    )
    assert made.status_code == 201
    assert made.json()["call_budget"]["limit"] == 7
    assert made.json()["call_budget"]["remaining"] == 7


def test_exhausted_calls_pause_without_starting_another_agent(tmp_path):
    lab = Lab(tmp_path, budget=BudgetConfig(max_order_calls=1))
    lab.task_id = lab.orch.enqueue_task(lab.repo, "encargo", lab.cfg).task_id
    paused = lab.go()
    assert (paused.status, paused.current_stage) == (TaskStatus.FAILED, "build")
    assert lab.calls == ["spec"]
    assert (Path(paused.worktree_path) / "app.py").read_text() == "VALUE = 0\n"
    steps = lab.store.list_step_runs(lab.task_id)
    breaker = [s for s in steps if s.runner == "budget_breaker"]
    assert breaker and breaker[-1].status == "paused"
    diag = lab.diagnose()
    assert diag.pause and diag.pause["kind"] == "call_budget"
    state = lab.store.call_balance(lab.task_id, lab.cfg.budget)
    assert (state["used"], state["limit"], state["remaining"]) == (1, 1, 0)


def test_continue_grants_five_and_resumes_once_from_pending_stage(tmp_path):
    lab = Lab(tmp_path, budget=BudgetConfig(max_order_calls=1))
    lab.task_id = lab.orch.enqueue_task(lab.repo, "encargo", lab.cfg).task_id
    assert lab.go().status == TaskStatus.FAILED
    resumed = lab.orch.retry_task(
        lab.task_id, config=lab.cfg, requested_by="web:operator"
    )
    assert (resumed.status, resumed.current_stage) == (TaskStatus.QUEUED, "build")
    state = lab.store.call_balance(lab.task_id, lab.cfg.budget)
    assert (state["used"], state["limit"], state["remaining"]) == (1, 6, 5)
    with pytest.raises(InvalidStateTransitionError):
        lab.orch.retry_task(lab.task_id, config=lab.cfg, requested_by="web:operator")
    assert lab.store.call_balance(lab.task_id, lab.cfg.budget)["limit"] == 6
    assert lab.go().status == TaskStatus.COMPLETED


@pytest.mark.parametrize("actor", ["bot:77", "agent:builder", "mcp:client"])
def test_agents_and_bots_cannot_extend_calls(tmp_path, actor):
    lab = Lab(tmp_path, budget=BudgetConfig(max_order_calls=1))
    lab.task_id = lab.orch.enqueue_task(lab.repo, "encargo", lab.cfg).task_id
    assert lab.go().status == TaskStatus.FAILED
    with pytest.raises(InvalidStateTransitionError, match="persona"):
        lab.orch.retry_task(lab.task_id, config=lab.cfg, requested_by=actor)
    assert lab.store.get_task(lab.task_id).status == TaskStatus.FAILED
    assert lab.store.call_balance(lab.task_id, lab.cfg.budget)["limit"] == 1


def test_review_pause_continues_without_number_and_adds_missing_calls(tmp_path):
    lab = Lab(
        tmp_path,
        audits=[rejected(finding("a")), rejected(finding("a")), APPROVED],
        budget=BudgetConfig(max_order_calls=5),
    )
    lab.task_id = lab.orch.enqueue_task(lab.repo, "encargo", lab.cfg).task_id
    paused = lab.go()
    assert paused.status == TaskStatus.FAILED
    diag = lab.diagnose()
    assert diag.pause and diag.pause["kind"] == "review"
    assert lab.store.call_balance(lab.task_id, lab.cfg.budget)["remaining"] == 0
    resumed = lab.orch.retry_task(
        lab.task_id, config=lab.cfg, requested_by="web:operator"
    )
    assert resumed.status == TaskStatus.QUEUED
    state = lab.store.call_balance(lab.task_id, lab.cfg.budget)
    assert (state["used"], state["limit"], state["remaining"]) == (5, 7, 2)
    from compass_factory.core.retry import deserialize_retry_state

    state_json = deserialize_retry_state(lab.store.get_task(lab.task_id).retry_state_json)
    assert state_json and state_json["corrections"] == 1
    end = lab.go()
    assert lab.calls.count("build") == 3
    assert end.error is None or "saldo" not in end.error and "límite de llamadas" not in end.error


def test_old_task_and_old_config_can_be_read_and_continued(tmp_path):
    repo = git_repo(tmp_path / "repo")
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_task("old", str(repo), "Old", "build")
    old_limits = BudgetConfig(max_order_calls=1)
    store.reserve_call("old", old_limits)
    store.record_step_run(
        "old",
        StepRunInput(
            stage_id="build",
            runner="budget_breaker",
            status="failure",
            error="Presupuesto del encargo agotado.",
        ),
    )
    store.transition_task("old", TaskStatus.FAILED, current_stage="build", error="agotado")
    cfg_file = tmp_path / "trusted.yaml"
    cfg_file.write_text(
        "budget: {max_order_calls: 10, max_month_calls: 1, experiment_calls: 1, experiment: true}"
    )
    cfg = CascadeConfigLoader().load(repo, global_config_path=cfg_file)
    from test_review_breaker import STAGES

    from compass_factory.adapters.git_worktree import GitWorktreeManager
    from compass_factory.adapters.workflow_loader import FileWorkflowLoader
    from compass_factory.core.models import (
        FactoryConfig,
        RoleRoutingConfig,
        VerificationCommands,
    )
    from compass_factory.core.orchestrator import SddPipelineOrchestrator
    from compass_factory.core.registry import RunnerRegistry

    orch_cfg = FactoryConfig(
        db_path=tmp_path / "factory.db",
        worktree_base_dir=tmp_path / "worktrees",
        brain_path=None,
        commands=VerificationCommands(
            test_cmd="true", lint_cmd="true", e2e_cmd="N/A", worktree_setup_cmd="N/A"
        ),
        roles={
            role: RoleRoutingConfig("fake", role)
            for role in ("spec_writer", "builder", "auditor")
        },
        stages=STAGES,
        budget=cfg.budget,
    )
    class _Fake:
        name = "fake"

        def run(self, request):
            raise AssertionError("Not needed for diagnostics")

    registry = RunnerRegistry()
    registry.register("fake", _Fake())
    from compass_factory.adapters.subprocess_checker import SubprocessChecker

    orch = SddPipelineOrchestrator(
        store=store,
        worktree_manager=GitWorktreeManager(orch_cfg.worktree_base_dir),
        runner_registry=registry,
        checker=SubprocessChecker(),
        workflow_loader=FileWorkflowLoader(),
    )
    diag = orch.diagnose_retry("old", config=orch_cfg)
    assert diag.pause and diag.pause["kind"] == "call_budget"
    resumed = orch.retry_task("old", config=orch_cfg, requested_by="web:operator")
    assert resumed.status == TaskStatus.QUEUED
    state = store.call_balance("old", orch_cfg.budget)
    assert (state["used"], state["limit"], state["remaining"]) == (1, 6, 5)


def test_web_continue_endpoint_resumes_once_and_refuses_bots(tmp_path):
    from test_web_api import TEST_TOKEN, _build_web_context

    lab = Lab(tmp_path, budget=BudgetConfig(max_order_calls=1))
    lab.task_id = lab.orch.enqueue_task(lab.repo, "encargo", lab.cfg).task_id
    assert lab.go().status == TaskStatus.FAILED
    ctx, _, _ = _build_web_context(tmp_path / "web")
    ctx.store, ctx.orchestrator = lab.store, lab.orch
    client = TestClient(create_web_app(ctx))
    client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
    url = f"/api/tasks/{lab.task_id}/continue"
    denied = client.post(url, json={"requested_by": "bot:77"})
    assert denied.status_code == 409
    assert lab.store.get_task(lab.task_id).status == TaskStatus.FAILED
    ok = client.post(url, json={})
    assert ok.status_code == 200
    assert ok.json()["task"]["status"] == "QUEUED"
    assert ok.json()["call_budget"]["limit"] == 6
    assert client.post(url, json={}).status_code == 409
    assert lab.store.call_balance(lab.task_id, lab.cfg.budget)["limit"] == 6


def test_preview_and_launch_use_web_budget_setting(tmp_path):
    from test_order_contract import ORDER
    from test_web_api import TEST_TOKEN, _build_web_context

    from compass_factory.core.backlog import BacklogService

    ctx, store, repo = _build_web_context(tmp_path)
    client = TestClient(create_web_app(ctx))
    client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
    patched = client.patch("/api/settings/budget", json={"max_order_calls": 7})
    assert patched.status_code == 200
    backlog = BacklogService(
        store=store, orchestrator=ctx.orchestrator, discovery_service=ctx.discovery_service
    )
    item = backlog.create_item(
        repo_alias="alpha", repo_path=repo, title="encargo", details_md=ORDER
    )
    shown = client.post("/api/contracts/preview", json={"item_id": item.item_id}).json()
    assert shown["max_calls"] == 7
    keys = ("terms", "digest", "source_rev")
    body = {"contract": {**{key: shown[key] for key in keys}, "confirm": True}}
    launched = client.post(f"/api/backlog/{item.item_id}/launch", json=body)
    assert launched.status_code in {200, 201}, launched.text
    assert store.get_task(launched.json()["task"]["task_id"]).status == TaskStatus.QUEUED


@pytest.mark.parametrize(
    "limits",
    [
        BudgetConfig(max_order_calls=3, chat_calls=5, max_month_calls=0),
        BudgetConfig(
            max_order_calls=3,
            max_month_calls=2,
            experiment_calls=1,
            experiment=True,
            chat_calls=1,
        ),
    ],
    ids=["chat-without-month", "chat-with-legacy-month"],
)
def test_chat_calls_do_not_add_monthly_cap_to_task(tmp_path, limits):
    from compass_factory.core.call_budget import BudgetStop

    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    for _ in range(3):
        store.reserve_call("task", limits)
    state = store.call_balance("task", limits)
    assert (state["used"], state["limit"], state["remaining"]) == (3, 3, 0)
    assert state["reason"] and "mes" not in state["reason"].lower()
    with pytest.raises(BudgetStop):
        store.reserve_call("task", limits)


def test_call_budget_pause_continues_from_the_pending_stage(tmp_path):
    lab = Lab(tmp_path, budget=BudgetConfig(max_order_calls=2))
    lab.task_id = lab.orch.enqueue_task(lab.repo, "encargo", lab.cfg).task_id
    paused = lab.go()
    assert (paused.status, paused.current_stage) == (TaskStatus.FAILED, "code_audit")
    assert lab.calls == ["spec", "build"]
    diag = lab.diagnose()
    assert diag.pause and diag.pause["kind"] == "call_budget"
    assert diag.recommended_stage == "code_audit"
    resumed = lab.orch.retry_task(
        lab.task_id, config=lab.cfg, requested_by="web:operator"
    )
    assert (resumed.status, resumed.current_stage) == (TaskStatus.QUEUED, "code_audit")
    assert lab.go().status == TaskStatus.COMPLETED


def test_continue_gives_five_more_calls_even_after_lowering_the_cap(tmp_path):
    from dataclasses import replace

    lab = Lab(tmp_path, budget=BudgetConfig(max_order_calls=2))
    lab.task_id = lab.orch.enqueue_task(lab.repo, "encargo", lab.cfg).task_id
    assert lab.go().status == TaskStatus.FAILED
    lowered = replace(lab.cfg, budget=replace(lab.cfg.budget, max_order_calls=1))
    resumed = lab.orch.retry_task(
        lab.task_id, config=lowered, requested_by="web:operator"
    )
    assert resumed.status == TaskStatus.QUEUED
    state = lab.store.call_balance(lab.task_id, lowered.budget)
    assert (state["used"], state["remaining"]) == (2, 5)


def test_token_budget_pause_is_not_a_call_budget_pause(tmp_path):
    from compass_factory.core.orchestrator import _compute_budget_effective_limit
    from compass_factory.core.review_breaker import current_pause

    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    store.create_task("t", str(tmp_path), "demo")
    store.record_step_run(
        "t",
        StepRunInput(
            stage_id="build",
            runner="budget_breaker",
            status="paused",
            summary=(
                "Pausa por llamadas · usadas=10 · limite=10 · llamadas=0 · revision=abc"
            ),
        ),
    )
    call_steps = store.list_step_runs("t")
    assert _compute_budget_effective_limit(call_steps, 1000) == 1000
    pause = current_pause(call_steps, [])
    assert pause and pause["kind"] == "call_budget"
    store.record_step_run(
        "t",
        StepRunInput(
            stage_id="build",
            runner="budget_breaker",
            status="paused",
            summary=(
                "Token budget reached: 1000/1000 tokens before 'build' (attempt 1); "
                "next_limit=2000."
            ),
        ),
    )
    steps = store.list_step_runs("t")
    assert _compute_budget_effective_limit(steps, 1000) == 2000
    assert current_pause(steps, []) is None


def test_failed_continue_validation_does_not_grant_calls(tmp_path):
    from compass_factory.core.models import RoleRoutingConfig

    lab = Lab(tmp_path, budget=BudgetConfig(max_order_calls=1))
    lab.task_id = lab.orch.enqueue_task(lab.repo, "encargo", lab.cfg).task_id
    assert lab.go().status == TaskStatus.FAILED
    with pytest.raises(ValueError, match="Unknown runner"):
        lab.orch.retry_task(
            lab.task_id,
            config=lab.cfg,
            requested_by="web:operator",
            role_overrides={"builder": RoleRoutingConfig("missing", "m")},
        )
    assert lab.store.get_task(lab.task_id).status == TaskStatus.FAILED
    assert lab.store.call_balance(lab.task_id, lab.cfg.budget)["limit"] == 1
    resumed = lab.orch.retry_task(
        lab.task_id, config=lab.cfg, requested_by="web:operator"
    )
    assert resumed.status == TaskStatus.QUEUED
    state = lab.store.call_balance(lab.task_id, lab.cfg.budget)
    assert (state["used"], state["limit"], state["remaining"]) == (1, 6, 5)


def test_failed_review_continue_validation_does_not_grant_calls(tmp_path):
    from compass_factory.core.models import RoleRoutingConfig

    lab = Lab(
        tmp_path,
        audits=[rejected(finding("a")), rejected(finding("a")), APPROVED],
        budget=BudgetConfig(max_order_calls=5),
    )
    lab.task_id = lab.orch.enqueue_task(lab.repo, "encargo", lab.cfg).task_id
    assert lab.go().status == TaskStatus.FAILED
    diag = lab.diagnose()
    assert diag.pause and diag.pause["kind"] == "review"
    with pytest.raises(ValueError, match="Unknown runner"):
        lab.orch.retry_task(
            lab.task_id,
            config=lab.cfg,
            requested_by="web:operator",
            role_overrides={"builder": RoleRoutingConfig("missing", "m")},
        )
    assert lab.store.call_balance(lab.task_id, lab.cfg.budget)["limit"] == 5
    resumed = lab.orch.retry_task(
        lab.task_id, config=lab.cfg, requested_by="web:operator"
    )
    assert resumed.status == TaskStatus.QUEUED
    state = lab.store.call_balance(lab.task_id, lab.cfg.budget)
    assert state["remaining"] >= 2
