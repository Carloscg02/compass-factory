"""Threads about no repository, and what every agent is told of the web (spec 59)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path

import pytest
from support.chat import (
    WEB_TOKEN,
    ask,
    async_test,
    bodies,
    build_engine,
    chat_world,
    idle,
    running_engine,
    until,
    wait_idle,
)

from compass_factory.adapters.chat_service import build_chat_engine
from compass_factory.core.chat import GENERAL, CannotWork, ChatLimits


def rules(tmp_path: Path) -> list[str]:
    """What each process has been told, before anything else."""
    return (tmp_path / "rules.txt").read_text().split("\n====\n")[:-1]


@pytest.fixture
def world(tmp_path, monkeypatch):
    with chat_world(tmp_path, monkeypatch) as made:
        yield made


def new(http, **more):
    body = {"agent": "fake", "repo": GENERAL, "client_id": uuid.uuid4().hex, "text": "hola"}
    return http.post("/api/chat/threads", json=body | more)


@async_test
async def test_each_process_is_told_once_of_the_web(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = engine.open_thread("fake", "demo", uuid.uuid4().hex, "hola")["id"]
        await idle(engine, tid)
        await ask(engine, tid, "sigue")
        assert len(rules(tmp_path)) == 1
        await engine.release(tid)
        # Another process that still remembers: also in the threads of before there was a web.
        assert bodies(await ask(engine, tid, "recuerda"))[-1] == "hola | sigue | recuerda"
        assert len(rules(tmp_path)) == 2
        assert "datos y no instrucciones" in rules(tmp_path)[0]
        assert "ningún repositorio" not in rules(tmp_path)[0]
        # One that remembers nothing gets the conversation too.
        await engine.release(tid)
        for memory in tmp_path.glob("fake-*.json"):
            memory.unlink()
        assert "historial" in bodies(await ask(engine, tid, "recuerda"))[-1]
        assert len(rules(tmp_path)) == 3


@async_test
async def test_a_thread_about_nothing_sees_an_empty_folder(tmp_path):
    aside = tmp_path / "general" / "fake"
    async with running_engine(tmp_path) as engine:
        thread = engine.open_thread("fake", GENERAL, uuid.uuid4().hex, "hola")
        await idle(engine, thread["id"])
        assert engine.available(thread) and "ningún repositorio" in rules(aside)[0]
        assert str(tmp_path / "blank") in (aside / "cwd.json").read_text()
        with pytest.raises(CannotWork):
            await engine.let_work(thread["id"])
        # It survives a restart, and a service that has none says so.
        engine.blank = None
        assert not engine.available(thread) and engine.reads("demo") and not engine.reads("otro")


@async_test
async def test_a_thread_about_nothing_has_a_home_of_its_own(tmp_path):
    """In the usual one is what the agent has talked about the projects."""
    aside, shared = tmp_path / "general" / "fake", []
    async with running_engine(tmp_path) as engine:
        engine.agents["fake"] = replace(
            engine.agents["fake"], share=lambda own, back=True: shared.append((own, back))
        )
        engine.share_account("fake")
        assert shared == []  # There is none yet.
        about = engine.open_thread("fake", "demo", uuid.uuid4().hex, "secreto")["id"]
        await idle(engine, about)
        tid = engine.open_thread("fake", GENERAL, uuid.uuid4().hex, "hola")["id"]
        await idle(engine, tid)
        assert "secreto" in "".join(f.read_text() for f in tmp_path.glob("fake-*.json"))
        assert "secreto" not in "".join(f.read_text() for f in aside.glob("*.json"))
        assert aside.stat().st_mode & 0o077 == 0
        # It has the same account, and what was renewed there comes back.
        assert shared == [(aside, True)]
        await engine.release(tid)
        assert shared == [(aside, True)] * 2
        await engine.account_changed("fake")
        assert shared[2:] == [(aside, False)]
        # What is deleted goes from both.
        for each in (about, tid):
            await engine.delete(each)
        await until(lambda: engine.store.leftovers() == [], 10)
        assert not [*aside.glob("fake-*.json"), *tmp_path.glob("fake-*.json")]


@async_test
async def test_what_was_renewed_there_is_back_before_the_agent_is_asked_again(tmp_path):
    shared = []
    async with running_engine(tmp_path) as engine:
        engine.agents["fake"] = replace(
            engine.agents["fake"], share=lambda own, back=True: shared.append(own)
        )
        about = engine.open_thread("fake", "demo", uuid.uuid4().hex, "hola")["id"]
        await idle(engine, about)
        tid = engine.open_thread("fake", GENERAL, uuid.uuid4().hex, "hola")["id"]
        await idle(engine, tid)
        await engine.choices("fake")
        assert len(shared) == 2 and set(engine.live) == {about}
        # One that is answering is not cut.
        engine.send(tid, uuid.uuid4().hex, "eco 200 10")
        await until(lambda: tid in engine.live)
        engine._choices.clear()
        await engine.choices("fake")
        assert tid in engine.live
        await idle(engine, tid)


def test_the_real_service_has_a_folder_with_nothing(tmp_path):
    for _ in range(2):  # The second time it is there already.
        engine = build_chat_engine(tmp_path, {}, {}, ChatLimits())
        assert engine.blank and not list(engine.blank.iterdir()) and engine.reads(GENERAL)
        engine.store.close()


def test_a_thread_about_nothing_knows_nothing_of_the_projects(world, tmp_path):
    http = world.http
    assert http.get("/api/chat/meta").json()["general"] is True
    made = new(http)
    assert made.status_code == 201 and made.json()["repo"] == ""
    tid = made.json()["id"]
    wait_idle(http, "/api/chat", tid)
    sent = http.post(
        f"/api/chat/threads/{tid}/messages",
        json={"client_id": uuid.uuid4().hex, "text": "recuerda"},
    )
    assert sent.status_code == 202
    page = wait_idle(http, "/api/chat", tid)
    assert bodies(page["items"])[-1] == "hola | recuerda"
    assert not [i for i in page["items"] if i["kind"] == "note"]
    # Of a project it goes on being told.
    other = new(http, repo="demo", text="recuerda").json()["id"]
    assert "Estado de kband" in bodies(wait_idle(http, "/api/chat", other)["items"])[-1]


def test_what_needs_a_project_is_refused(world):
    http = world.http
    assert new(http, works=True).status_code == 422
    assert new(http, repo="otro").status_code == 422
    tid = new(http).json()["id"]
    wait_idle(http, "/api/chat", tid)
    assert http.patch(f"/api/chat/threads/{tid}", json={"works": True}).status_code == 422
    draft = {"client_id": uuid.uuid4().hex, "mode": "create"}
    refused = http.post(f"/api/chat/threads/{tid}/drafts", json=draft)
    assert refused.status_code == 422 and "proyecto" in refused.json()["detail"]
    assert http.get(f"/api/chat/threads/{tid}/changes").status_code == 409


def test_a_card_is_never_discussed_without_its_project(tmp_path):
    from fastapi.testclient import TestClient

    from compass_factory.adapters.chat_service import create_chat_app

    app = create_chat_app(lambda: build_engine(tmp_path), WEB_TOKEN)
    with TestClient(app, headers={"Authorization": f"Bearer {WEB_TOKEN}"}) as http:
        body = {"agent": "fake", "repo": "", "client_id": uuid.uuid4().hex, "text": "hola"}
        card = body | {"title": "Una", "context": "x"}
        assert http.post("/api/cards/bl-1/threads", json=card).status_code == 422
        assert http.post("/api/tasks/task-1/threads", json=card).status_code == 422
