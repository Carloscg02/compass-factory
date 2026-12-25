"""Spec 43: the contract and its later differences through the API, the CLI and Telegram."""

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_order_contract import ORDER
from test_review_pause_channels import telegram
from test_web_api import TEST_TOKEN, _build_web_context
from typer.testing import CliRunner

from compass_factory.adapters.web_api import create_web_app
from compass_factory.cli import app
from compass_factory.core.backlog import BacklogService
from compass_factory.core.models import TaskStatus


@pytest.fixture
def lab(tmp_path):
    ctx, store, repo = _build_web_context(tmp_path)
    client = TestClient(create_web_app(ctx))
    client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
    backlog = BacklogService(
        store=store, orchestrator=ctx.orchestrator, discovery_service=ctx.discovery_service
    )
    item = backlog.create_item(
        repo_alias="alpha", repo_path=repo, title="encargo", details_md=ORDER
    )
    return ctx, store, repo, client, backlog, item


def test_api_previews_the_contract_only_while_it_can_be_launched(lab):
    ctx, _, _, client, backlog, item = lab
    url = f"/api/backlog/{item.item_id}"
    assert client.get(url).json()["contract"] == {
        "confirmed": True, "gaps": [], "open_decisions": [],
        "surfaces": ["app.py", "src/", "tests/", "feature.py", "feature.txt", "test_feature.py"],
    }
    backlog.update_item(item.item_id, details_md="**Por decidir:** el formato")
    shown = client.get(url).json()["contract"]
    assert shown["confirmed"] is False and shown["open_decisions"] == ["el formato"]
    assert len(shown["gaps"]) == 4
    assert client.post(f"{url}/launch", json={}).status_code in {200, 201}
    assert client.get(url).json()["contract"] is None


def test_every_channel_shows_a_later_change_before_retrying(lab, tmp_path):
    ctx, store, repo, client, backlog, item = lab
    _, task = backlog.launch_item(item.item_id, config=ctx.config)
    url = f"/api/tasks/{task.task_id}"
    assert client.get(url).json()["order_change"] is None
    backlog.update_item(item.item_id, details_md=ORDER.replace("un entero", "texto"))
    store.transition_task(task.task_id, TaskStatus.RUNNING)
    store.transition_task(task.task_id, TaskStatus.FAILED, error="boom")

    detail = client.get(url).json()
    assert "+- usar texto" in detail["order_change"]
    assert detail["retry_diagnostics"]["order_change"] == detail["order_change"]

    (repo / "factory.yaml").write_text(
        f"db_path: {ctx.config.db_path}\nworktree_base_dir: {ctx.config.worktree_base_dir}\n"
    )
    base = ["retry", task.task_id, "--repo", str(repo), "--diagnose"]
    assert "usar texto" in CliRunner().invoke(app, base, env={"COLUMNS": "200"}).output
    data = json.loads(CliRunner().invoke(app, [*base, "--json"]).stdout)
    assert "+- usar texto" in data["order_change"]

    bot = SimpleNamespace(store=store, orch=ctx.orchestrator, cfg=ctx.config, repo=repo)
    client = telegram(bot, f"retry_options:{task.task_id}")
    assert "usar texto" in client.sent_messages[0]["text"]
