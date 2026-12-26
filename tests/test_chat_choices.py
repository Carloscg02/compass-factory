"""Which model answers, and how much it thinks: chosen in each thread (spec 56)."""

from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace

import pytest
from support.chat import (
    ask,
    async_test,
    begin,
    bodies,
    build_engine,
    chat_world,
    fake_agents,
    idle,
    running_engine,
    until,
    wait_idle,
)
from support.installed import account, asked

from compass_factory.core.chat import NotOffered
from compass_factory.ports.chat import AgentError, AgentExited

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
    assert world.told()[-2:] == [["model", "fake/listo"], ["effort", "high"]]

    # Only what is named changes, and it is told to the agent with the next message.
    changed = http.patch(place, json={"options": {"effort": "low"}})
    assert changed.json()["options"] == HIGH | {"effort": "low"}
    before = len(world.told())
    for text in ("sigue", "y sigue"):
        http.post(f"{place}/messages", json={"client_id": uuid.uuid4().hex, "text": text})
        page = wait_idle(http, "/api/chat", made["id"])
    assert world.told()[before:] == [["model", "fake/listo"], ["effort", "low"]]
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
            await engine.check("fake", {}, {"mode": "auto"})
        engine.choose(tid, {"model": "no-existe"})
        end = (await ask(engine, tid, "no te pierdas"))[-1]
        assert end["status"] == "failed" and "«no-existe»" in end["data"]["detail"]
        engine.choose(tid, {"model": "fake/listo", "effort": "no-existe"})
        assert "«no-existe»" in (await ask(engine, tid, "otra"))[-1]["data"]["detail"]
        engine.choose(tid, {"model": "fake/listo", "effort": "low"})
        # The message that was not asked is not lost.
        items = await ask(engine, tid, "recuerda")
        assert items[-1]["status"] == "done" and "no te pierdas" in bodies(items)[-1]


def test_each_model_has_its_own_efforts(world):
    http, place = world.http, "/api/chat/agents/fake/choices"
    kinds = lambda model: [o["kind"] for o in http.get(place, params=model).json()]  # noqa: E731
    assert kinds({"model": "fake/listo"}) == ["model", "effort"]
    assert kinds({"model": "fake/simple"}) == ["model"]
    simple = {"model": "fake/simple"}
    assert http.post("/api/chat/threads", json=new(options=HIGH | simple)).status_code == 422
    made = http.post("/api/chat/threads", json=new(options=HIGH)).json()
    wait_idle(http, "/api/chat", made["id"])
    # The effort of before goes away with a model that has none, and nothing fails.
    changed = http.patch(f"/api/chat/threads/{made['id']}", json={"options": simple})
    assert changed.json()["options"] == simple
    body = {"client_id": uuid.uuid4().hex, "text": "sigue"}
    http.post(f"/api/chat/threads/{made['id']}/messages", json=body)
    page = wait_idle(http, "/api/chat", made["id"])
    assert page["items"][-1]["status"] == "done"
    refused = http.patch(f"/api/chat/threads/{made['id']}", json={"options": {"effort": "high"}})
    assert refused.status_code == 422


def test_two_screens_at_once_lose_nothing(world, monkeypatch):
    http, engine = world.http, world.engine
    made = http.post("/api/chat/threads", json=new()).json()
    wait_idle(http, "/api/chat", made["id"])
    place, checked = f"/api/chat/threads/{made['id']}", engine.check

    async def slowly(name, options, chosen):
        result = await checked(name, options, chosen)
        await asyncio.sleep(0.2 if "effort" in chosen else 0)
        return result

    monkeypatch.setattr(engine, "check", slowly)
    with ThreadPoolExecutor() as both:
        for chosen in ({"effort": "high"}, {"model": "fake/listo"}):
            both.submit(http.patch, place, json={"options": chosen})
    assert http.get(place).json()["thread"]["options"] == HIGH | {"model": "fake/listo"}


@async_test
async def test_a_model_that_is_gone_is_not_changed_in_silence(tmp_path):
    async with running_engine(tmp_path) as engine:
        gone = {"model": "retirado"}
        with pytest.raises(NotOffered):
            await engine.check("fake", gone, {"effort": "high"})
        assert await engine.check("fake", gone, {"model": "fake/listo"}) == {"model": "fake/listo"}


@async_test
async def test_the_efforts_are_those_of_the_model_of_the_operator(tmp_path):
    async with running_engine(tmp_path) as engine:
        fake = replace(engine.agents["fake"], options={"model": "fake/simple"})
        engine.agents["fake"] = fake
        assert [(o["id"], o["value"]) for o in await engine.choices("fake")] == [
            ("model", "fake/simple")
        ]


@async_test
async def test_taking_the_account_away_ends_who_was_asking(tmp_path):
    async with running_engine(tmp_path) as engine:
        engine.agents |= fake_agents(tmp_path, start_delay=5)
        for wait in (0, 0.3):
            asking = asyncio.create_task(engine.choices("fake"))
            await asyncio.sleep(wait)
            await until(lambda: engine._looking)
            process = engine._looking["fake"]
            async with asyncio.timeout(3):
                await engine.release_agent("fake")
                with pytest.raises((AgentExited, AgentError)):
                    await asking
            assert not process.alive and not engine._choices and not engine._looking
        engine.closed.add("fake")
        with pytest.raises(AgentExited):
            await engine.choices("fake")


@async_test
async def test_one_that_hangs_does_not_hold_the_others(tmp_path):
    async with running_engine(tmp_path) as engine:
        slow = fake_agents(tmp_path, start_delay=5)["fake"]
        engine.agents["slow"] = replace(slow, name="slow")
        asking = asyncio.create_task(engine.choices("slow"))
        await until(lambda: engine._looking)
        async with asyncio.timeout(3):
            assert await engine.choices("fake")
        await engine.release_agent("slow")
        with pytest.raises((AgentExited, AgentError)):
            await asking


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


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bwrap")
@async_test
async def test_claude_says_what_it_has_and_gets_what_was_chosen(tmp_path):
    mine = account(tmp_path, "claude")
    async with running_engine(tmp_path) as engine:
        claude = mine.agent.agent(mine.folder, mine.home)
        free = replace(claude, billed=lambda: False, ready=lambda: True)
        engine.agents["claude"] = free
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
