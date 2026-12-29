"""Spec 43: the contract through the API of kband, the CLI and Telegram."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from order_contract_support import confirmed
from test_order_contract import (
    ORDER,
    QUESTION,
    UNDECIDED,
    also_writes,
    consumer,
    discovery_brief,
    head,
)
from test_review_pause_channels import buttons, telegram
from test_telegram_decision_buttons import FakeTelegramClient
from test_web_api import TEST_TOKEN, _build_web_context
from test_web_api_auth_and_rest import _build_test_context
from typer.testing import CliRunner

from compass_factory.adapters.config_loader import CascadeConfigLoader
from compass_factory.adapters.notifiers import TelegramNotifier
from compass_factory.adapters.web_api import create_web_app
from compass_factory.cli import app
from compass_factory.core.backlog import BacklogService
from compass_factory.core.contract import load_contract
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


def preview(client, **body):
    return client.post("/api/contracts/preview", json=body)


def confirmation(shown, confirm=True):
    keys = ("terms", "digest", "source_rev")
    return {"contract": {**{key: shown[key] for key in keys}, "confirm": confirm}}


def contract_of(store, task_id):
    return load_contract(store.get_task(task_id).contract_json)


def test_kband_confirms_exactly_what_it_showed_and_resends_safely(lab):
    ctx, store, _, client, _, item = lab
    shown = preview(client, item_id=item.item_id).json()
    assert shown["gaps"] == [] and shown["max_calls"] == ctx.config.budget.max_order_calls
    assert shown["terms"]["resultado"] == "la aplicación guarda el valor nuevo"
    url, body = f"/api/backlog/{item.item_id}/launch", confirmation(shown)
    first = client.post(url, json=body)
    assert first.status_code in {200, 201}, first.text
    task_id = first.json()["task"]["task_id"]
    agreed = contract_of(store, task_id)
    assert agreed.confirmed and agreed.confirmation.by == "web:operator"
    # After a restart the same request finds the same task. Another content is rejected.
    again = TestClient(create_web_app(ctx), headers=dict(client.headers)).post(url, json=body)
    assert again.json()["task"]["task_id"] == task_id and len(store.list_tasks()) == 1
    body["contract"]["digest"] = "0" * 64
    assert client.post(url, json=body).status_code == 409


def test_edits_are_checked_by_the_server_before_confirming(lab):
    _, store, _, client, _, item = lab
    terms = preview(client, item_id=item.item_id).json()["terms"]
    terms["alcance"]["permitir"] = ["../fuera"]
    shown = preview(client, item_id=item.item_id, terms=terms).json()
    assert any("../fuera" in gap for gap in shown["gaps"])
    url = f"/api/backlog/{item.item_id}/launch"
    refused = client.post(url, json=confirmation(shown))
    assert refused.status_code in {400, 422} and "../fuera" in refused.text
    terms["alcance"]["permitir"] = ["app.py"]
    # Edited without checking again: the digest belongs to other terms.
    assert client.post(url, json=confirmation({**shown, "terms": terms})).status_code == 409
    terms["fusionar"] = True
    assert preview(client, item_id=item.item_id, terms=terms).status_code in {400, 422}
    assert store.list_tasks() == []


def test_a_change_after_opening_is_a_conflict(lab):
    _, store, _, client, backlog, item = lab
    shown = preview(client, item_id=item.item_id).json()
    backlog.update_item(item.item_id, details_md=UNDECIDED)
    response = client.post(f"/api/backlog/{item.item_id}/launch", json=confirmation(shown))
    assert response.status_code == 409 and "ha cambiado" in response.text
    assert store.list_tasks() == []


def test_open_questions_prevent_confirming_but_not_working_assisted(lab):
    _, store, _, client, backlog, item = lab
    backlog.update_item(item.item_id, details_md=UNDECIDED)
    shown = preview(client, item_id=item.item_id).json()
    assert any(QUESTION in gap for gap in shown["gaps"])
    url = f"/api/backlog/{item.item_id}/launch"
    assert client.post(url, json=confirmation(shown)).status_code in {400, 422}
    launched = client.post(url, json=confirmation(shown, confirm=False))
    assert launched.status_code in {200, 201}
    assert not contract_of(store, launched.json()["task"]["task_id"]).confirmed


def test_launching_without_a_contract_stays_assisted(lab):
    _, store, _, client, _, item = lab
    launched = client.post(f"/api/backlog/{item.item_id}/launch", json={})
    assert not contract_of(store, launched.json()["task"]["task_id"]).confirmed


@pytest.mark.parametrize("confirm", [True, False])
def test_conversation_is_confirmed_from_kband(lab, monkeypatch, confirm):
    ctx, store, _, client, backlog, item = lab
    runner = ctx.orchestrator._runner_registry.get("agy")
    original = runner.run
    monkeypatch.setattr(
        type(runner), "run", lambda self, req: replace(original(req), output=discovery_brief())
    )
    _, session, _ = backlog.start_discovery_from_item(item.item_id, config=ctx.config)
    url = f"/api/discovery/sessions/{session.session_id}"
    assert "```contrato" not in client.get(url).json()["session"]["latest_brief"]
    shown = preview(client, session_id=session.session_id).json()
    body = confirmation(shown) if confirm else {}
    response = client.post(f"{url}/confirm", json=body)
    assert response.status_code in {200, 201}, response.text
    task_id = response.json()["task"]["task_id"]
    assert contract_of(store, task_id).confirmed is confirm
    assert client.post(f"{url}/confirm", json=body).json()["task"]["task_id"] == task_id


@pytest.mark.parametrize("output", ["", "---DISCOVERY_BRIEF---\n\n---END_DISCOVERY_BRIEF---"])
def test_empty_discovery_turn_explains_the_missing_contract(lab, monkeypatch, output):
    ctx, store, _, client, _, _ = lab
    runner = ctx.orchestrator._runner_registry.get("agy")
    original = runner.run
    monkeypatch.setattr(
        type(runner), "run", lambda self, req: replace(original(req), output=output)
    )

    idea = "En el historial, avisa si faltan dependencias."
    created = client.post(
        "/api/discovery/sessions", json={"repo_alias": "alpha", "initial_idea": idea}
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert "contrato" in body["reply"].lower()
    assert "ready" not in body["reply"].lower()
    session = body["session"]
    assert session["turns"][-1]["content"] == body["reply"]
    assert not session.get("latest_brief")
    assert session["has_contract_draft"] is False
    shown = preview(client, session_id=session["session_id"]).json()
    assert shown["gaps"] and not shown["terms"]["criterios"]

    url = f"/api/discovery/sessions/{session['session_id']}/confirm"
    response = client.post(url, json=confirmation(shown, confirm=False))
    assert response.status_code in {200, 201}, response.text
    task = store.get_task(response.json()["task"]["task_id"])
    assert task.context_brief.count(idea) == 1
    assert not load_contract(task.contract_json).confirmed


def test_one_short_idea_freezes_the_contract_drafted_by_discovery(lab, monkeypatch):
    ctx, store, _, client, _, _ = lab
    runner = ctx.orchestrator._runner_registry.get("agy")
    original = runner.run
    calls = []

    def answer(self, request):
        calls.append(request)
        # Windows line endings can appear in the runner output.
        return replace(original(request), output=discovery_brief().replace("\n", "\r\n"))

    monkeypatch.setattr(type(runner), "run", answer)
    created = client.post(
        "/api/discovery/sessions",
        json={"repo_alias": "alpha", "initial_idea": "Guarda el nuevo valor."},
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["session"]["session_id"]
    shown = preview(client, session_id=session_id).json()
    assert not shown["errors"] and not shown["gaps"]
    assert shown["terms"]["resultado"] == "la aplicación guarda el valor nuevo"
    assert [c["id"] for c in shown["terms"]["criterios"]] == ["CA-1"]

    response = client.post(
        f"/api/discovery/sessions/{session_id}/confirm", json=confirmation(shown)
    )
    assert response.status_code in {200, 201}, response.text
    frozen = contract_of(store, response.json()["task"]["task_id"])
    assert frozen.confirmed and frozen.terms.criteria[0].proof == "new-seam-test"
    assert created.json()["session"]["has_contract_draft"] is True
    assert calls[0].prompt.count("Guarda el nuevo valor.") == 1
    assert len(calls) == 1


def test_preview_needs_the_credential_and_something_to_show(lab):
    ctx, _, _, client, _, item = lab
    anonymous = TestClient(create_web_app(ctx))
    assert preview(anonymous, item_id=item.item_id).status_code == 401
    assert preview(client, item_id="no-existe").status_code == 404
    assert preview(client).status_code in {400, 422}


def test_every_channel_shows_a_later_change_before_retrying(lab):
    ctx, store, repo, client, backlog, item = lab
    _, task = backlog.launch_item(item.item_id, config=ctx.config)
    url = f"/api/tasks/{task.task_id}"
    assert client.get(url).json()["order_change"] is None
    backlog.update_item(item.item_id, details_md=ORDER.replace("un entero", "texto"))
    store.transition_task(task.task_id, TaskStatus.RUNNING)
    store.transition_task(task.task_id, TaskStatus.FAILED, error="boom")

    detail = client.get(url).json()
    assert "+    respuesta: texto" in detail["order_change"]
    assert detail["retry_diagnostics"]["order_change"] == detail["order_change"]

    (repo / "factory.yaml").write_text(
        f"db_path: {ctx.config.db_path}\nworktree_base_dir: {ctx.config.worktree_base_dir}\n"
    )
    base = ["retry", task.task_id, "--repo", str(repo), "--diagnose"]
    assert "respuesta: texto" in CliRunner().invoke(app, base, env={"COLUMNS": "200"}).output
    data = json.loads(CliRunner().invoke(app, [*base, "--json"]).stdout)
    assert "respuesta: texto" in data["order_change"]

    bot = SimpleNamespace(store=store, orch=ctx.orchestrator, cfg=ctx.config, repo=repo)
    client = telegram(bot, f"retry_options:{task.task_id}")
    assert "respuesta: texto" in client.sent_messages[0]["text"]


def test_kband_and_the_terminal_show_the_calls_that_were_agreed(tmp_path):
    ctx, store, _, _, repo = _build_test_context(tmp_path)
    trusted = tmp_path / "trusted.yaml"
    ctx.global_config_path = trusted
    trusted.write_text("budget: {max_order_calls: 1, max_month_calls: 9}")
    cfg = CascadeConfigLoader().load(repo, global_config_path=trusted)
    ctx.orchestrator.enqueue_task(
        repo, "encargo", cfg, task_id="t", **confirmed("encargo", cfg)
    )
    trusted.write_text("budget: {max_order_calls: 6, max_month_calls: 9}")
    client = TestClient(create_web_app(ctx), headers={"Authorization": f"Bearer {TEST_TOKEN}"})
    args = ["budget", "t", "--db", str(ctx.config.db_path), "--global-config", str(trusted)]
    shown = CliRunner().invoke(app, [*args, "--json"])
    assert shown.exit_code == 0, shown.output
    assert json.loads(shown.stdout) == client.get("/api/tasks/t").json()["call_budget"]
    assert json.loads(shown.stdout)["order_remaining"] == 1


def test_telegram_buttons_say_which_revision_was_shown(tmp_path):
    lab, _, _, _ = consumer(tmp_path)
    client = FakeTelegramClient()
    lab.notify = TelegramNotifier(client=client, chat_ids=[7]).notify
    also_writes(lab, "extra.py")
    lab.task_id = lab.orch.enqueue_task(
        lab.repo, "encargo", lab.cfg, context_brief=ORDER, pause_after_spec=True
    ).task_id
    lab.go()
    lab.orch.approve_task(lab.task_id, config=lab.cfg)
    lab.go()
    shown = buttons(client.sent_messages[-1])
    short = head(lab)[:12]
    assert f"approve:{lab.task_id}:{short}" in shown
    assert f"approve_only:{lab.task_id}:{short}" in shown
    assert all(len(data.encode()) <= 64 for data in shown)  # Limit of Telegram.
    # A button of an earlier message has no revision, so it cannot accept the new file.
    old = telegram(lab, f"approve:{lab.task_id}", f"/approve {lab.task_id}")
    assert all("extra.py" in message["text"] for message in old.sent_messages)
    assert lab.store.get_task(lab.task_id).status == TaskStatus.AWAITING_APPROVAL
    telegram(lab, f"approve_only:{lab.task_id}:{short}")
    assert lab.store.get_task(lab.task_id).status == TaskStatus.COMPLETED
