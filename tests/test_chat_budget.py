"""Agents that cost money: what they need to be offered, and what each message uses (spec 54)."""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import subprocess
import uuid
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import HTTPException
from support.chat import (
    ask,
    async_test,
    begin,
    build_engine,
    chat_world,
    idle,
    running_engine,
    wait_idle,
)
from typer.testing import CliRunner

from compass_factory.adapters import chat_agents
from compass_factory.adapters.chat_agents import CLAUDE, CODEX, claude_login, opencode_agent
from compass_factory.adapters.chat_budget import ChatBudget
from compass_factory.adapters.chat_state import StateSource
from compass_factory.adapters.config_loader import ConfigLoadError, _parse_budget
from compass_factory.adapters.sqlite_store import SqliteTaskStore
from compass_factory.cli import app as cli
from compass_factory.core.chat import Unpaid
from compass_factory.core.models import BudgetConfig

CHARGE = "c" * 32


@pytest.fixture
def world(tmp_path, monkeypatch):
    """kband with six calls a month for the factory and two of them for the chat."""
    with chat_world(tmp_path, monkeypatch) as made:
        made.calls = 2
        given = lambda self: replace(  # noqa: E731
            self.config.budget, max_month_calls=6, chat_calls=made.calls
        )
        budget = property(lambda self: ChatBudget(self.store, given(self)))
        monkeypatch.setattr(StateSource, "budget", budget)
        bill(made.engine)
        yield made


def bill(engine, billed: bool = True) -> None:
    engine.agents["fake"] = replace(engine.agents["fake"], billed=lambda: billed)


def calls(world) -> list[tuple[str, int | None]]:
    with closing(sqlite3.connect(world.db)) as db:
        return db.execute("SELECT root,tokens FROM budget_calls ORDER BY rowid").fetchall()


def new(text: str = "hola", **more) -> dict:
    body = {"agent": "fake", "repo": "demo", "client_id": uuid.uuid4().hex, "text": text}
    return body | more


def test_each_message_uses_a_call_before_the_agent_is_asked(world):
    http, account = world.http, f"chat-{datetime.now(UTC):%Y-%m}"
    left = {"remaining": 2, "reason": None}
    assert http.get("/api/chat/budget").json() == left
    first = new()
    tid = http.post("/api/chat/threads", json=first).json()["id"]
    assert len(calls(world)) == 1
    wait_idle(http, "/api/chat", tid)
    # The tokens are written down when somebody looks.
    assert http.get("/api/chat/budget").json() == left | {"remaining": 1}
    assert calls(world) == [(account, 42)]

    # The same one again, a wrong one, and one while it answers: nobody asked the agent.
    assert http.post("/api/chat/threads", json=first).json()["id"] == tid
    path = f"/api/chat/threads/{tid}/messages"
    lost = {"client_id": uuid.uuid4().hex, "text": "hola", "images": ["f" * 32]}
    assert http.post(path, json=lost).status_code == 422
    assert len(calls(world)) == 1
    slow = {"client_id": uuid.uuid4().hex, "text": "eco 60 10"}
    # The browser cannot bring its own.
    accepted = http.post(path, json=slow | {"charge": CHARGE})
    assert accepted.status_code == 202 and accepted.json()["charge"] != CHARGE
    assert http.get("/api/chat/budget").json()["remaining"] == 0
    wait_idle(http, "/api/chat", tid)
    refused = http.post(path, json={"client_id": uuid.uuid4().hex, "text": "otra"})
    assert (refused.status_code, "ya ha usado" in refused.json()["detail"]) == (409, True)
    assert len(calls(world)) == 2
    wait_idle(http, "/api/chat", tid)

    # The last one, sent again because its answer was lost, did arrive.
    assert http.post(path, json=slow).json()["id"] == accepted.json()["id"]
    assert http.post("/api/chat/threads", json=first).json()["id"] == tid
    assert len(calls(world)) == 2

    # The person decides that this month there are more, and only for the chat.
    world.calls = 5
    assert http.get("/api/chat/budget").json()["remaining"] == 0
    grant = ["budget-grant", account, "--extra", "1", "--decision", "una-mas", "--db", world.db]
    for _ in range(2):
        assert CliRunner().invoke(cli, [str(word) for word in grant]).exit_code == 0
    assert http.get("/api/chat/budget").json() == left | {"remaining": 1}
    assert http.post(path, json={"client_id": uuid.uuid4().hex, "text": "otra"}).status_code == 202
    wait_idle(http, "/api/chat", tid)

    # Asking for an item is one more message, and those that cost nothing go on.
    draft = {"client_id": uuid.uuid4().hex, "mode": "create"}
    assert http.post(f"/api/chat/threads/{tid}/drafts", json=draft).status_code == 409
    bill(world.engine, False)
    assert http.post(f"/api/chat/threads/{tid}/drafts", json=draft).status_code == 202
    wait_idle(http, "/api/chat", tid)
    assert len(calls(world)) == 3


def test_busy_refusals_give_the_call_back(world):
    world.calls = 3
    tid = world.http.post("/api/chat/threads", json=new("eco 60 10")).json()["id"]
    path = f"/api/chat/threads/{tid}/messages"
    refused = world.http.post(path, json={"client_id": uuid.uuid4().hex, "text": "otra"})
    assert refused.status_code == 409 and len(calls(world)) == 1


def test_every_way_of_starting_a_thread_pays(world):
    world.calls = 6
    http = world.http
    card = {"title": "Una", "summary": "s", "repo_alias": "demo", "priority": "P1"}
    item = http.post("/api/backlog", json=card).json()["item"]["item_id"]
    body = new()
    tid = http.post(f"/api/chat/cards/{item}/threads", json=body).json()["id"]
    wait_idle(http, "/api/chat", tid)
    assert len(calls(world)) == 1
    draft = {"client_id": uuid.uuid4().hex, "mode": "update"}
    assert http.post(f"/api/chat/threads/{tid}/drafts", json=draft).status_code == 202
    wait_idle(http, "/api/chat", tid)
    assert len(calls(world)) == 2
    launched = http.post(f"/api/backlog/{item}/launch", json={})
    task = launched.json()["item"]["task_id"]
    tid = http.post(f"/api/chat/tasks/{task}/threads", json=new()).json()["id"]
    wait_idle(http, "/api/chat", tid)
    assert len(calls(world)) == 3


def test_without_a_decision_of_the_person_nothing_is_paid(world):
    world.calls = 0
    refused = world.http.post("/api/chat/threads", json=new())
    assert (refused.status_code, "budget.chat_calls" in refused.json()["detail"]) == (409, True)
    assert "budget.chat_calls" in world.http.get("/api/chat/budget").json()["reason"]
    assert world.http.get("/api/chat/threads").json() == [] and calls(world) == []


def test_the_chat_and_the_factory_share_the_month(tmp_path):
    store = SqliteTaskStore(tmp_path / "factory.db")
    store.initialize()
    config = BudgetConfig(max_order_calls=6, max_month_calls=4, chat_calls=3)
    for n in range(3):
        store.reserve_call(f"task-{n}", config)
    budget = ChatBudget(store, config)
    answers = {"meta": {"agents": [{"name": "a", "billed": True}]}, "spent": {}}
    service = lambda method, path, body=None: answers[path]  # noqa: E731
    assert budget.balance(service) == {"remaining": 1, "reason": None}

    def broken(paid):
        raise HTTPException(503, "no contesta")

    def unpaid(paid):
        assert paid == {}
        raise HTTPException(402, "sin reserva")

    # What was used cannot be given back.
    used = store.reserve_call("task-9", BudgetConfig(max_order_calls=6, max_month_calls=5))
    store.finish_call(used, 5)
    store.cancel_call(used)
    assert store.call_balance("task-9", config)["month_remaining"] == 0
    with closing(sqlite3.connect(tmp_path / "factory.db")) as db, db:
        db.execute("DELETE FROM budget_calls WHERE id=?", (used,))

    # Nobody knows whether the agent was asked: it counts.
    with pytest.raises(HTTPException):
        budget.pay(service, "a", broken)
    left = budget.balance(service)
    assert left["remaining"] == 0 and "contando la fábrica" in left["reason"]
    with pytest.raises(HTTPException) as refused:
        budget.pay(service, "a", unpaid)
    assert refused.value.status_code == 409
    # And the factory notices what the chat used.
    assert store.call_balance("task-9", config)["month_remaining"] == 0


def test_only_the_operator_decides_how_much():
    base = BudgetConfig()
    given = {"max_order_calls": 6, "max_month_calls": 30, "experiment_calls": 5}
    assert _parse_budget(base, given, global_layer=True).chat_calls == 0
    assert _parse_budget(base, given | {"chat_calls": 25}, global_layer=True).chat_calls == 25
    for wrong in (26, -1, True, "5"):
        with pytest.raises(ConfigLoadError):
            _parse_budget(base, given | {"chat_calls": wrong}, global_layer=True)
    with pytest.raises(ConfigLoadError):
        _parse_budget(base, {"chat_calls": 1}, global_layer=False)


@async_test
async def test_the_service_does_not_ask_without_a_reservation(tmp_path):
    async with running_engine(tmp_path) as engine:
        free = await begin(engine, "hola")
        bill(engine)
        before = len(engine.store.page(free))
        with pytest.raises(Unpaid):
            engine.send(free, uuid.uuid4().hex, "hola")
        with pytest.raises(Unpaid):
            engine.draft(free, uuid.uuid4().hex, "create")
        with pytest.raises(Unpaid):
            engine.open_thread("fake", "demo", uuid.uuid4().hex, "hola")
        assert len(engine.store.page(free)) == before and len(engine.store.threads()) == 1
        assert engine.store.thread(free)["status"] == "idle"
        engine.send(free, uuid.uuid4().hex, "hola", charge=CHARGE)
        await idle(engine, free)
        assert engine.store.page(free)[-1]["data"]["charge"] == CHARGE
        assert engine.store.spent([CHARGE, "d" * 32]) == {CHARGE: 42}


@async_test
async def test_an_agent_without_its_account_is_not_available(tmp_path):
    engine = build_engine(tmp_path)
    thread = {"agent": "fake", "repo": "demo"}
    assert engine.available(thread)
    engine.agents["fake"] = replace(engine.agents["fake"], ready=lambda: False)
    assert not engine.available(thread)
    engine.store.close()


def test_one_without_its_account_is_not_offered(world):
    agent = world.engine.agents["fake"]
    world.engine.agents["fake"] = replace(agent, ready=lambda: False)
    assert world.http.get("/api/chat/meta").json()["agents"] == []
    bill(world.engine, False)
    assert world.http.post("/api/chat/threads", json=new()).status_code == 422


@async_test
async def test_it_starts_in_the_mode_that_limits_it_or_not_at_all(tmp_path, caplog):
    caplog.set_level(logging.CRITICAL)
    async with running_engine(tmp_path) as engine:
        options = {"mode": "read-only", "model": "raro"}
        meta = {"claudeCode": {"options": {}}}
        engine.agents["fake"] = replace(engine.agents["fake"], options=options, meta=meta)
        tid = await begin(engine, "hola")
        told = [json.loads(line) for line in (tmp_path / "options.jsonl").read_text().splitlines()]
        assert told == [{"_meta": meta}, ["mode", "read-only"], ["model", "raro"]]
        # Again in a session that goes on.
        await engine.release(tid)
        await ask(engine, tid, "sigue")
        assert len((tmp_path / "options.jsonl").read_text().splitlines()) == 6
        # A model that is gone is not the end; a mode that is gone is.
        for name, status in (("model", "done"), ("mode", "failed")):
            engine.agents["fake"] = replace(engine.agents["fake"], options={name: "no-existe"})
            await engine.release(tid)
            engine.send(tid, uuid.uuid4().hex, "sigue")
            await idle(engine, tid)
            assert engine.store.page(tid)[-1]["status"] == status


def test_opencode_costs_money_when_it_has_an_account(tmp_path):
    agent = opencode_agent(Path("/usr/bin/true"), tmp_path / "home", tmp_path / "no")
    assert not agent.billed()
    account = tmp_path / "home/.local/share/opencode/auth.json"
    account.parent.mkdir(parents=True)
    account.write_text("{}")
    assert not agent.billed()
    account.write_text('{"openai": {"type": "api"}}')
    assert agent.billed()


def installed(folder: Path, package: str, script: str) -> Path:
    """An agent installed with npm, whose node is a shell."""
    path = folder / "node_modules" / package / "dist/index.js"
    path.parent.mkdir(parents=True)
    path.write_text(script)
    (folder / "node").symlink_to("/usr/bin/bash")
    return folder


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bwrap")
def test_the_jail_of_an_installed_agent(tmp_path):
    script = "echo $0; echo x > $0 || echo no; echo x > a || echo no; echo x > ~/a && echo si; env"
    folder = installed(tmp_path / "codex", CODEX.package, script)
    agent = CODEX.agent(folder, tmp_path / "home", "gpt-6-sol")
    repo = tmp_path / "repo"
    repo.mkdir()
    launch = agent.launch(repo)
    done = subprocess.run(launch.argv, env=launch.env, capture_output=True, text=True, timeout=20)
    said = done.stdout.splitlines()
    assert said[:4] == [
        f"/run/package/node_modules/{CODEX.package}/dist/index.js",
        "no",
        "no",
        "si",
    ]
    assert "OPENCODE" not in done.stdout
    assert agent.options["model"] == "gpt-6-sol" and agent.options["mode"] == "read-only"
    assert CODEX.options["model"] != "gpt-6-sol"
    assert agent.billed() and not agent.ready()
    (tmp_path / "home/.codex").mkdir()
    (tmp_path / "home/.codex/auth.json").write_text("{}")
    assert agent.ready()


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bwrap")
@async_test
async def test_codex_deletes_a_session_instead_of_putting_it_away(tmp_path):
    folder = installed(tmp_path / "codex", CODEX.package, "")
    program = folder / "node_modules/@openai/codex/bin/codex.js"
    program.parent.mkdir(parents=True)
    program.write_text('echo "$*" >>~/asked; [ ! -e ~/broken ] || exit 1; rm ~/rollout-$3.jsonl')
    home, session = tmp_path / "home", str(uuid.uuid4())
    agent = CODEX.agent(folder, home)
    talk = home / f"rollout-{session}.jsonl"
    talk.write_text("hola")
    (home / "broken").touch()
    with pytest.raises(RuntimeError):
        await agent.forget(session)
    (home / "broken").unlink()
    await agent.forget(session)
    assert not talk.exists()
    # Already gone: there is nothing to try again.
    await agent.forget(session)
    assert set((home / "asked").read_text().splitlines()) == {f"delete --force {session}"}
    for wrong in ("--all", "-" * 36, "*" * 36):
        with pytest.raises(ValueError):
            await agent.forget(wrong)


def test_what_is_not_installed_is_not_there(tmp_path):
    assert CLAUDE.agent(tmp_path / "nada", tmp_path / "home") is None


def test_the_key_of_claude_is_private_and_replaces_what_was_there(tmp_path):
    home, outside = tmp_path / "home", tmp_path / "chat.db"
    outside.write_text("hilos")
    (home / ".claude").mkdir(parents=True)
    for place in (".claude/settings.json", ".claude/settings.json.new", CLAUDE.account):
        (home / place).symlink_to(outside)
    claude_login(home, "sk-ant-nueva")
    assert outside.read_text() == "hilos"
    key = home / CLAUDE.account
    assert key.read_text() == "sk-ant-nueva" and key.stat().st_mode & 0o777 == 0o600
    settings = json.loads((home / ".claude/settings.json").read_text())
    assert settings == {"apiKeyHelper": f"cat /home/agent/{CLAUDE.account}"}
    shutil.rmtree(home / ".claude")
    (home / ".claude").symlink_to(tmp_path)
    with pytest.raises(OSError):
        claude_login(home, "sk-ant-nueva")


def test_the_commands(tmp_path, monkeypatch):
    agents, data = tmp_path / "agents", tmp_path / "data"
    installed(agents / "claude", CLAUDE.package, "")
    installed(agents / "codex", CODEX.package, "")

    def login(name: str, given: str = ""):
        where = ["--data-dir", str(data), "--agents-dir", str(agents)]
        return CliRunner().invoke(cli, ["chat-login", name, *where], input=given)

    key = "sk-ant-" + "k" * 40
    done = login("claude", f"{key}\n")
    assert done.exit_code == 0 and key not in done.output
    assert (data / "claude-home" / CLAUDE.account).read_text() == key
    assert login("claude", "corta\n").exit_code == 1
    assert login("otro").exit_code == 1
    monkeypatch.setattr(chat_agents, "codex_login", lambda folder, home: 0)
    assert login("codex").exit_code == 0
    monkeypatch.setattr(chat_agents, "codex_login", lambda folder, home: 1)
    assert login("codex").exit_code == 1

    # And what the service offers with them.
    made = {}
    monkeypatch.setenv("COMPASS_CHAT_TOKEN", "t" * 40)
    monkeypatch.setattr(chat_agents, "find_opencode", lambda: None)
    monkeypatch.setattr("uvicorn.run", lambda app, **options: made.update(app=app))
    monkeypatch.setattr(
        "compass_factory.adapters.chat_service.build_chat_engine",
        lambda data_dir, agents, repos, limits: made.update(agents=agents),
    )
    monkeypatch.setattr(
        "compass_factory.adapters.chat_service.create_chat_app", lambda build, *rest: build()
    )
    serve = ["chat-serve", "--repo", f"demo={tmp_path}", "--data-dir", str(data)]
    serve += ["--agents-dir", str(agents)]
    assert CliRunner().invoke(cli, [*serve, "--model", "claude=sonnet"]).exit_code == 0
    offered = made["agents"]
    assert {name: agent.ready() for name, agent in offered.items()} == {
        "codex": False,
        "claude": True,
    }
    assert offered["claude"].options == {"mode": "default", "model": "sonnet"}
    for wrong in ("claude", "otro=x"):
        assert CliRunner().invoke(cli, [*serve, "--model", wrong]).exit_code == 1
