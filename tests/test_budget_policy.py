"""The autonomous worker needs operator limits even on its first call."""

import pytest

from compass_factory.adapters.config_loader import CascadeConfigLoader, ConfigLoadError
from compass_factory.core.models import BudgetConfig, RunRequest, RunResult, RunStatus


def test_only_global_call_limits_can_authorize_work(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    cfg = tmp_path / "trusted.yaml"
    cfg.write_text("budget: {max_order_calls: 5, max_month_calls: 40, experiment_calls: 4}")
    loader = CascadeConfigLoader()
    (repo / "factory.yaml").write_text("budget: {max_task_tokens: 200}")
    budget = loader.load(repo, global_config_path=cfg).budget
    assert (budget.max_order_calls, budget.max_month_calls, budget.experiment_calls) == (5, 40, 4)
    (repo / "factory.yaml").write_text("budget: {max_order_calls: 100}")
    with pytest.raises(ConfigLoadError):
        loader.load(repo, global_config_path=cfg)


@pytest.mark.parametrize(
    "policy",
    [
        "max_order_calls: true",
        "max_order_calls: -1",
        "chat_calls: -1",
        "chat_calls: true",
    ],
)
def test_bad_limit_rejected(tmp_path, policy):
    cfg = tmp_path / "trusted.yaml"
    cfg.write_text("budget: {" + policy + "}")
    with pytest.raises(ConfigLoadError):
        CascadeConfigLoader().load(tmp_path, global_config_path=cfg)


@pytest.mark.parametrize(
    "policy",
    [
        "max_month_calls: 2",
        "max_order_calls: 2, max_month_calls: 4, experiment_calls: 5",
        "max_order_calls: 2, max_month_calls: 4, experiment: true",
        "max_order_calls: 2, max_month_calls: 4, experiment: 1",
    ],
)
def test_legacy_limits_are_ignored_and_config_still_loads(tmp_path, policy):
    cfg = tmp_path / "trusted.yaml"
    cfg.write_text("budget: {" + policy + "}")
    loaded = CascadeConfigLoader().load(tmp_path, global_config_path=cfg).budget
    assert loaded.max_order_calls == (2 if "max_order_calls" in policy else 10)


def test_missing_limits_block_autonomous_but_not_manual_calls(tmp_path):
    from compass_factory.core.call_budget import BudgetStop, run_budgeted

    class Agent:
        calls = 0

        def run(self, request):
            self.calls += 1
            return RunResult(status=RunStatus.SUCCESS, exit_code=0, output="ok")

    from compass_factory.adapters.sqlite_store import SqliteTaskStore

    store = SqliteTaskStore(tmp_path / "empty.db")
    store.initialize()
    agent = Agent()
    request = RunRequest(tmp_path, "go")
    with pytest.raises(BudgetStop):
        run_budgeted(
            store, "t", BudgetConfig(require_call_limits=True, max_order_calls=0), agent, request
        )
    assert agent.calls == 0
    run_budgeted(store, "t", BudgetConfig(), agent, request)
    assert agent.calls == 1


def test_balance_matches_cli_and_kband_after_explicit_grant(tmp_path):
    import json

    from fastapi.testclient import TestClient
    from test_web_api_auth_and_rest import TEST_TOKEN, _build_test_context
    from typer.testing import CliRunner

    from compass_factory.adapters.web_api import create_web_app
    from compass_factory.cli import app

    ctx, store, _, _, repo = _build_test_context(tmp_path)
    store.create_task("t", str(repo), "demo")
    trusted = tmp_path / "trusted.yaml"
    trusted.write_text(
        "budget: {max_order_calls: 1, max_month_calls: 1, experiment_calls: 1, experiment: true}"
    )
    ctx.global_config_path = trusted
    cfg = CascadeConfigLoader().load(repo, global_config_path=trusted)
    store.reserve_call("t", cfg.budget)
    client = TestClient(create_web_app(ctx))
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
    args = ["t", "--db", str(ctx.config.db_path)]
    runner = CliRunner()

    def check():
        response = client.get("/api/tasks/t", headers=headers)
        assert response.status_code == 200
        cli = runner.invoke(app, ["budget", *args, "--global-config", str(trusted), "--json"])
        assert cli.exit_code == 0, cli.output
        payload = json.loads(cli.stdout)
        assert response.json()["call_budget"] == payload
        assert "month_remaining" not in payload and "pool" not in payload
        return payload

    blocked = check()
    from compass_factory.core.models import TaskStatus

    store.transition_task("t", TaskStatus.RUNNING)
    store.transition_task("t", TaskStatus.COMPLETED)
    denied = client.post("/api/tasks/t/ask", headers=headers, json={"question": "Next?"})
    assert denied.status_code == 409 and "Presupuesto" in denied.json()["detail"]
    assert (blocked["used"], blocked["limit"], blocked["remaining"]) == (1, 1, 0)
    assert blocked["order_remaining"] == 0
    assert blocked["reason"] and blocked["resume"] and blocked["uncertain"] == 1
    plain = runner.invoke(app, ["budget", *args, "--global-config", str(trusted)])
    assert plain.exit_code == 0 and "faltan 0" in plain.stdout and "mes" not in plain.stdout.lower()
    assert runner.invoke(app, ["budget-grant", *args, "--extra", "2"]).exit_code != 0
    for _ in range(2):
        result = runner.invoke(app, ["budget-grant", *args, "--extra", "2", "--decision", "op-42"])
        assert result.exit_code == 0, result.output
    updated = check()
    assert (updated["used"], updated["limit"], updated["remaining"]) == (1, 3, 2)
    assert updated["reason"] is None


def test_missing_configuration_cannot_reopen_an_already_limited_task(tmp_path):
    from compass_factory.adapters.sqlite_store import SqliteTaskStore
    from compass_factory.core.call_budget import BudgetStop, run_budgeted

    class Agent:
        def run(self, request):
            raise AssertionError("Should never spend without the original budget")

    store = SqliteTaskStore(tmp_path / "db")
    store.initialize()
    store.reserve_call("existing", BudgetConfig(max_order_calls=1, max_month_calls=2))
    with pytest.raises(BudgetStop):
        run_budgeted(store, "existing", BudgetConfig(), Agent(), RunRequest(tmp_path, "go"))
