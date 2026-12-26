"""Spec 38: the same numbered decision through the CLI, the API and Telegram."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from test_review_breaker import Lab, finding, paused_lab, rejected
from test_telegram_decision_buttons import FakeTelegramClient
from test_web_api import TEST_TOKEN, _build_web_context
from typer.testing import CliRunner

from compass_factory.adapters.notifiers import TelegramNotifier
from compass_factory.adapters.web_api import create_web_app
from compass_factory.cli import app
from compass_factory.core.models import TaskStatus, TelegramUpdate
from compass_factory.core.telegram_bot import TelegramBotService


def test_cli_shows_the_pause_and_requires_its_number(tmp_path):
    lab = paused_lab(tmp_path)
    pause = lab.diagnose().pause["id"]
    (lab.repo / "factory.yaml").write_text(
        f"db_path: {lab.cfg.db_path}\nworktree_base_dir: {lab.cfg.worktree_base_dir}\n"
    )
    cli = CliRunner()
    base = ["retry", lab.task_id, "--repo", str(lab.repo)]
    shown = cli.invoke(app, [*base, "--diagnose"], env={"COLUMNS": "200"})
    assert shown.exit_code == 0, shown.output
    for label in ("Continuar con tope", "Dividir", "Cambiar modelo", "Aparcar", "Rescatar"):
        assert label in shown.output
    data = json.loads(cli.invoke(app, [*base, "--diagnose", "--json"]).stdout)
    assert data["pause"]["id"] == pause

    refused = cli.invoke(app, base)
    assert refused.exit_code == 1 and str(pause) in refused.output
    accepted = cli.invoke(
        app, [*base, "--pause", str(pause), "--max-corrections", "2", "--json"]
    )
    assert accepted.exit_code == 0, accepted.output
    assert json.loads(accepted.stdout)["status"] == "QUEUED"
    assert cli.invoke(app, [*base, "--pause", str(pause)]).exit_code == 1


@pytest.fixture
def web(tmp_path):
    lab = paused_lab(tmp_path)
    ctx, _, _ = _build_web_context(tmp_path / "web")
    ctx.store, ctx.orchestrator = lab.store, lab.orch
    client = TestClient(create_web_app(ctx))
    client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"
    return lab, client


def test_api_resumes_once_and_cannot_approve(web):
    lab, client = web
    url = f"/api/tasks/{lab.task_id}"
    plan = client.get(f"{url}/retry-plan").json()
    pause = plan["pause"]["id"]
    assert client.get(url).json()["retry_diagnostics"]["pause"]["id"] == pause
    for body in ({"merge": True}, {"merge": False}, {}):
        assert client.post(f"{url}/approve", json=body).status_code == 409
    assert client.post(f"{url}/retry", json={}).status_code == 409
    assert client.post(f"{url}/retry", json={"pause_id": pause - 1}).status_code == 409
    for cap in (0, 6):
        body = {"pause_id": pause, "max_corrections": cap}
        assert client.post(f"{url}/retry", json=body).status_code == 400
    body = {"pause_id": pause, "max_corrections": True}
    assert client.post(f"{url}/retry", json=body).status_code == 422
    body = {"pause_id": pause, "max_corrections": 2}
    assert client.post(f"{url}/retry", json=body).json()["task"]["status"] == "QUEUED"
    assert client.post(f"{url}/retry", json=body).status_code == 409


def telegram(lab: Lab, *data: str) -> FakeTelegramClient:
    updates = [
        TelegramUpdate(update_id=n, chat_id=7, callback_query_id=f"c{n}", callback_data=item)
        if ":" in item
        else TelegramUpdate(update_id=n, chat_id=7, text=item)
        for n, item in enumerate(data, 1)
    ]
    client = FakeTelegramClient([updates])
    TelegramBotService(
        client=client,
        store=lab.store,
        orchestrator=lab.orch,
        config_resolver=lambda _: lab.cfg,
        allowed_chat_ids=[7],
        repo_aliases={"demo": lab.repo},
        default_repo=lab.repo,
    ).poll_once()
    return client


def buttons(message: dict) -> list[str]:
    return [b.callback_data for row in message["inline_keyboard"] for b in row]


def test_telegram_notice_leads_to_numbered_buttons_that_expire(tmp_path):
    lab = paused_lab(tmp_path)
    client = FakeTelegramClient()
    TelegramNotifier(client, [7]).notify(lab.events[-1])
    (notice,) = client.sent_messages
    assert "Revisión en pausa" in notice["text"]
    assert buttons(notice) == [f"retry_options:{lab.task_id}", f"park:{lab.task_id}"]

    (options,) = telegram(lab, f"retry_options:{lab.task_id}").sent_messages
    assert "Rescatar" in options["text"]
    resume = next(b for b in buttons(options) if b.startswith("retry_stage:build:"))
    assert all(len(b.encode()) <= 64 for b in buttons(options))

    telegram(lab, f"retry:{lab.task_id}")  # A button without a pause number decides nothing.
    assert lab.store.get_task(lab.task_id).status == TaskStatus.FAILED
    telegram(lab, resume)
    assert lab.store.get_task(lab.task_id).status == TaskStatus.QUEUED
    lab.go()
    telegram(lab, resume)
    assert lab.store.get_task(lab.task_id).status == TaskStatus.FAILED


def test_telegram_command_sets_the_cap(tmp_path):
    lab = Lab(tmp_path, audits=[rejected(finding("a"))] * 9)
    lab.start()
    pause = lab.diagnose().pause["id"]
    telegram(lab, f"/retry {lab.task_id} --pause x --max-corrections 2")
    assert lab.store.get_task(lab.task_id).status == TaskStatus.FAILED
    telegram(lab, f"/retry {lab.task_id} --pause {pause} --max-corrections 2 revisa el borde")
    history = lab.diagnose().retry_history
    assert history[-1]["note"] == "revisa el borde" and history[-1]["pause_id"] == pause
