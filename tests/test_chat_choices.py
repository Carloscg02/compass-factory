"""Which model answers, and how much it thinks: chosen in each thread (spec 56)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from dataclasses import replace

import pytest
from support.chat import (
    ask,
    async_test,
    begin,
    build_engine,
    chat_world,
    idle,
    running_engine,
    until,
    wait_idle,
)
from support.installed import account, asked

from compass_factory.core.chat import NotOffered

HIGH = {"model": "fake/listo", "effort": "high"}


@pytest.fixture
def world(tmp_path, monkeypatch):
    with chat_world(tmp_path, monkeypatch) as made:
        made.told = lambda: told(tmp_path)
        yield made


def told(tmp_path) -> list:
    """What the agent was asked to set, in order."""
    found = tmp_path / "options.jsonl"
    return [json.loads(line) for line in found.read_text().splitlines()] if found.exists() else []


def new(**more) -> dict:
    body = {"agent": "fake", "repo": "demo", "client_id": uuid.uuid4().hex, "text": "hola"}
    return body | more


def test_a_thread_starts_with_what_was_chosen_and_changes_later(world):
    http = world.http
    offered = http.get("/api/chat/agents/fake/choices").json()
    assert [(o["id"], o["kind"], o["value"]) for o in offered] == [
        ("model", "model", "fake/ciego"),
        ("effort", "effort", "low"),
    ]
    assert offered[0]["options"][0] == {"value": "fake/ciego", "name": "Ciego"}

    made = http.post("/api/chat/threads", json=new(options=HIGH)).json()
    assert made["options"] == HIGH
    place = f"/api/chat/threads/{made['id']}"
    wait_idle(http, "/api/chat", made["id"])
    assert world.told() == [["model", "fake/listo"], ["effort", "high"]]

    # Only what is named changes, and it is told to the agent with the next message.
    changed = http.patch(place, json={"options": {"effort": "low"}})
    assert changed.json()["options"] == HIGH | {"effort": "low"}
    assert len(world.told()) == 2
    for text in ("sigue", "y sigue"):
        http.post(f"{place}/messages", json={"client_id": uuid.uuid4().hex, "text": text})
        page = wait_idle(http, "/api/chat", made["id"])
    assert world.told()[2:] == [["model", "fake/listo"], ["effort", "low"]]
    # It is the same conversation, and its name is changed in the same place.
    assert not [i for i in page["items"] if i["data"].get("reason") == "context_restored"]
    assert http.patch(place, json={"title": "Otro"}).json()["options"]["effort"] == "low"


def test_nothing_else_can_be_chosen(world):
    http = world.http
    made = http.post("/api/chat/threads", json=new()).json()
    wait_idle(http, "/api/chat", made["id"])
    for options in ({"mode": "auto"}, {"model": "otro"}, {"effort": "fake/listo"}, {"x": "y"}):
        assert http.post("/api/chat/threads", json=new(options=options)).status_code == 422
        refused = http.patch(f"/api/chat/threads/{made['id']}", json={"options": options})
        assert refused.status_code == 422
    assert len(http.get("/api/chat/threads").json()) == 1 and world.told() == []
    assert http.get("/api/chat/agents/otro/choices").status_code == 404


@async_test
async def test_what_an_agent_offers_is_asked_once_and_leaves_nothing(tmp_path):
    async with running_engine(tmp_path) as engine:
        engine.agents["fake"] = replace(engine.agents["fake"], options={"effort": "high"})
        first = await engine.choices("fake")
        assert [option["value"] for option in first] == ["fake/ciego", "high"]
        await until(lambda: not list(tmp_path.glob("fake-*.json")))
        assert await engine.choices("fake") is first and not engine._sessions
        # Another account may have others.
        await engine.release_agent("fake")
        assert await engine.choices("fake") is not first


@async_test
async def test_the_mode_is_always_ours_and_a_model_that_goes_is_told(tmp_path):
    async with running_engine(tmp_path) as engine:
        engine.agents["fake"] = replace(engine.agents["fake"], options={"mode": "read-only"})
        tid = await begin(engine, "hola")
        # Not even written by hand in the database.
        engine.store.choose(tid, HIGH | {"mode": "auto"})
        await ask(engine, tid, "sigue")
        assert told(tmp_path)[1:] == [
            ["model", "fake/listo"],
            ["effort", "high"],
            ["mode", "read-only"],
        ]

        with pytest.raises(NotOffered):
            await engine.check("fake", {"mode": "auto"})
        engine.choose(tid, {"model": "no-existe"})
        end = (await ask(engine, tid, "otra"))[-1]
        assert end["status"] == "failed" and "«no-existe»" in end["data"]["detail"]
        engine.choose(tid, {"model": "fake/listo", "effort": "no-existe"})
        assert "«no-existe»" in (await ask(engine, tid, "otra"))[-1]["data"]["detail"]
        engine.choose(tid, {"effort": "low"})
        assert (await ask(engine, tid, "vuelve"))[-1]["status"] == "done"


@async_test
async def test_it_survives_a_restart(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        engine.choose(tid, HIGH)
    async with running_engine(tmp_path) as engine:
        assert engine.store.thread(tid)["options"] == HIGH
        await ask(engine, tid, "sigue")
        assert told(tmp_path) == [["model", "fake/listo"], ["effort", "high"]]


@async_test
async def test_a_model_that_is_chosen_is_looked_at_again_for_images(tmp_path):
    async with running_engine(tmp_path) as engine:
        seen = []

        async def sees(current: str) -> str | None:
            seen.append(current)
            return current

        engine.agents["fake"] = replace(engine.agents["fake"], sees=sees)
        tid = await begin(engine, "hola")
        image = engine.store.add_image("image/png", b"x")
        engine.send(tid, uuid.uuid4().hex, "mira", images=[image])
        await idle(engine, tid)
        engine.choose(tid, HIGH)
        await ask(engine, tid, "y ahora")
        assert seen == ["fake/ciego", "fake/listo"]


def test_the_threads_of_before_have_nothing_chosen(tmp_path):
    engine = build_engine(tmp_path)
    tid = engine.store.create_thread("fake", "demo", "Antiguo")["id"]
    engine.store.close()
    with closing(sqlite3.connect(tmp_path / "chat.db")) as db:
        db.execute("ALTER TABLE threads DROP COLUMN options")
        db.commit()
    engine = build_engine(tmp_path)
    assert engine.store.thread(tid)["options"] == {}
    engine.store.close()


@async_test
async def test_claude_says_what_it_has_and_gets_what_was_chosen(tmp_path):
    mine = account(tmp_path, "claude")
    async with running_engine(tmp_path) as engine:
        claude = mine.agent.agent(mine.folder, mine.home)
        engine.agents["claude"] = replace(claude, billed=lambda: False)
        offered = {option["id"]: option for option in await engine.choices("claude")}
        assert {"opus", "sonnet", "haiku"} < {o["value"] for o in offered["model"]["options"]}
        assert offered["effort"]["value"] == "default" and not asked(mine.home)
        given = ("claude", "demo", uuid.uuid4().hex, "hola")
        tid = engine.open_thread(*given, options={"model": "opus", "effort": "high"})["id"]
        await idle(engine, tid)
        engine.choose(tid, {"effort": "default"})
        await ask(engine, tid, "sigue")
        first, second = (" ".join(json.loads(line)["args"]) for line in asked(mine.home))
        assert "--model opus --effort high" in first
        assert "--model opus" in second and "--effort" not in second
        engine.choose(tid, {"model": "raro"})
        assert "«raro»" in (await ask(engine, tid, "otra"))[-1]["data"]["detail"]
        assert len(asked(mine.home)) == 2
