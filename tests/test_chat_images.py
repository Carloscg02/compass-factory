"""Showing screenshots to the agent (spec 53)."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
import uuid
from dataclasses import replace

import httpx
import pytest
from support.chat import (
    ask,
    async_test,
    begin,
    bodies,
    build_engine,
    chat_world,
    idle,
    running_engine,
    wait_idle,
)

from compass_factory.adapters import chat_agents, chat_service, sqlite_chat_store
from compass_factory.adapters.chat_agents import _models, _pick, opencode_agent
from compass_factory.core.chat import Busy
from compass_factory.ports.chat import NoRoom

JPEG = b"\xff\xd8\xff\xe0" + b"ZAFIRO" * 100
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 50


def upload(engine, data: bytes = JPEG) -> str:
    return engine.store.add_image("image/jpeg", data)


async def look(engine, thread_id: str, text: str, *images: str) -> str:
    engine.send(thread_id, uuid.uuid4().hex, text, None, images)
    await idle(engine, thread_id)
    return bodies(engine.store.page(thread_id, limit=200))[-1]


def notes(engine, thread_id: str, reason: str) -> list[dict]:
    items = engine.store.page(thread_id, limit=200)
    return [i["data"] for i in items if i["kind"] == "note" and i["data"]["reason"] == reason]


@async_test
async def test_the_agent_sees_them_with_a_model_that_can(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        assert notes(engine, tid, "sees") == []
        one, two = upload(engine), upload(engine, PNG)
        said = await look(engine, tid, "¿qué pone?", one, two)
        assert said == "Veo 2 con fake/con-vista: image/jpeg:808 image/jpeg:80 | ¿qué pone?"
        assert engine.store.page(tid, limit=200)[-4]["data"] == {"images": [one, two]}
        assert notes(engine, tid, "sees") == [{"reason": "sees", "model": "fake/con-vista"}]
        # It stays: another model would make up what was there. And it is said once.
        await ask(engine, tid, "sigue")
        await engine.release(tid)
        await ask(engine, tid, "sigue")
        assert (tmp_path / "model.txt").read_text() == "fake/con-vista"
        assert len(notes(engine, tid, "sees")) == 1


@async_test
async def test_without_text_and_from_the_first_message(tmp_path):
    async with running_engine(tmp_path) as engine:
        image = upload(engine)
        thread = engine.open_thread("fake", "demo", uuid.uuid4().hex, "", images=[image])
        assert thread["title"] == "Captura"
        await idle(engine, thread["id"])
        assert "Mira la imagen" in bodies(engine.store.page(thread["id"]))[-1]


@pytest.mark.parametrize("agent", ["ciego", "sin-modelo"])
@async_test
async def test_an_agent_that_cannot_see_does_not_pretend(tmp_path, agent):
    async def none(current: str) -> None:
        return None

    async with running_engine(tmp_path) as engine:
        sees = none if agent == "sin-modelo" else None
        engine.agents["fake"] = replace(engine.agents["fake"], sees=sees)
        tid = await begin(engine, "hola")
        engine.send(tid, uuid.uuid4().hex, "mira", None, [upload(engine)])
        await idle(engine, tid)
        end = engine.store.page(tid)[-1]
        assert end["status"] == "failed" and "vea imágenes" in end["data"]["detail"]
        assert notes(engine, tid, "sees") == []
        # Talking goes on without them: both sides are told, and nothing written is lost.
        assert bodies(await ask(engine, tid, "hola"))[-1] == "Recibido: hola"
        await ask(engine, tid, "sigue")
        assert notes(engine, tid, "sees") == [{"reason": "sees", "model": None}]
        [memory] = [m for m in memories(tmp_path) if "sigue" in m]
        assert "[usuario]\n(Con 1 imagen.)\nmira" in memory and "Quizá no puedas ver" in memory


def memories(tmp_path) -> list[str]:
    """What the agent was told in each of its sessions."""
    files = tmp_path.glob("fake-*.json")
    return ["\n".join(json.loads(file.read_text(encoding="utf-8"))) for file in files]


@pytest.mark.parametrize("lost", ["no-model", "refused"])
@async_test
async def test_it_does_not_go_back_in_silence_to_a_model_that_cannot_see(tmp_path, lost):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        await look(engine, tid, "mira", upload(engine))
        before = engine.agents["fake"]
        gone = (lambda _: _one(None)) if lost == "no-model" else (lambda _: _one("no-existe"))
        engine.agents["fake"] = replace(before, sees=gone)
        await engine.release(tid)
        await ask(engine, tid, "¿qué más ponía?")
        assert engine.store.page(tid)[-1]["status"] == "done"
        assert [n["model"] for n in notes(engine, tid, "sees")] == ["fake/con-vista", None]
        assert "Quizá no puedas ver" in memories(tmp_path)[0]
        engine.agents["fake"] = before
        await ask(engine, tid, "¿y ahora?")
        await ask(engine, tid, "¿y ahora?")
        models = [n["model"] for n in notes(engine, tid, "sees")]
        assert models == ["fake/con-vista", None, "fake/con-vista"]
        assert memories(tmp_path)[0].count("Quizá no puedas ver") == 1


@pytest.mark.parametrize("seen_before", [0, 1])
@async_test
async def test_when_a_model_sees_again_it_gets_what_it_missed(tmp_path, seen_before):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        for _ in range(seen_before):
            await look(engine, tid, "la primera", upload(engine))
        able = engine.agents["fake"]
        engine.agents["fake"] = replace(able, sees=lambda _: _one(None))
        await engine.release(tid)
        engine.send(tid, uuid.uuid4().hex, "la segunda", None, [upload(engine)])
        await idle(engine, tid)
        assert engine.store.page(tid)[-1]["status"] == "failed"
        await ask(engine, tid, "vale, espero")
        engine.agents["fake"] = able
        said = await look(engine, tid, "compáralas")
        assert said.startswith(f"Veo {seen_before + 1} con fake/con-vista")
        # Once is enough.
        assert not (await look(engine, tid, "sigue")).startswith("Veo")
        await engine.release(tid)
        assert not (await look(engine, tid, "sigue")).startswith("Veo")
        # And with a new one, that one goes too.
        engine.agents["fake"] = replace(able, sees=lambda _: _one(None))
        await engine.release(tid)
        await ask(engine, tid, "otra vez a ciegas")
        engine.agents["fake"] = able
        said = await look(engine, tid, "y esta", upload(engine))
        assert said.startswith(f"Veo {seen_before + 2} con")


@async_test
async def test_a_thread_that_starts_with_an_image_nobody_sees_goes_on(tmp_path):
    async with running_engine(tmp_path) as engine:
        engine.agents["fake"] = replace(engine.agents["fake"], sees=None)
        thread = engine.open_thread("fake", "demo", uuid.uuid4().hex, "a", images=[upload(engine)])
        await idle(engine, thread["id"])
        assert engine.store.page(thread["id"])[-1]["status"] == "failed"
        await ask(engine, thread["id"], "hola")
        assert engine.store.page(thread["id"])[-1]["status"] == "done"


@async_test
async def test_it_asks_for_a_model_once_for_each_process_and_says_the_one_in_use(tmp_path):
    asked = []

    async def sees(current: str) -> str:
        asked.append(current)
        return "fake/con-vista"

    async with running_engine(tmp_path) as engine:
        engine.agents["fake"] = replace(engine.agents["fake"], sees=sees)
        tid = await begin(engine, "hola")
        await look(engine, tid, "mira", upload(engine))
        await ask(engine, tid, "sigue")
        assert asked == ["fake/ciego"]
        await engine.release(tid)
        await ask(engine, tid, "sigue")
        assert asked == ["fake/ciego", "fake/ciego"]


@async_test
async def test_it_can_be_stopped_while_it_looks_for_a_model(tmp_path):
    async def slow(current: str) -> None:
        await asyncio.sleep(60)

    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        engine.agents["fake"] = replace(engine.agents["fake"], sees=slow)
        engine.send(tid, uuid.uuid4().hex, "mira", None, [upload(engine)])
        await asyncio.sleep(0.2)
        started = time.monotonic()
        assert engine.cancel(tid)
        await idle(engine, tid)
        assert time.monotonic() - started < 3
        assert engine.store.page(tid)[-1]["data"]["reason"] == "cancelled"
        # What it did not get to see, it gets with the next message.
        engine.agents["fake"] = replace(engine.agents["fake"], sees=lambda _: _one())
        assert (await look(engine, tid, "sigue")).startswith("Veo 1 con fake/con-vista")


async def _one(model: str | None = "fake/con-vista") -> str | None:
    return model


@async_test
async def test_an_agent_that_lost_its_memory_gets_the_last_ones(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        images = [upload(engine, JPEG + bytes([n])) for n in range(6)]
        await look(engine, tid, "tres", *images[:3])
        await look(engine, tid, "más", *images[3:], images[0])
        assert engine.store.last_images(tid, 4) == [*images[3:], images[0]]
        assert engine.store.last_images(tid, 9) == [*images[1:], images[0]]
        assert engine.store.last_images(tid, 5) == [images[2], *images[3:], images[0]]
        await engine.release(tid)
        for memory in tmp_path.glob("fake-*.json"):
            memory.unlink()
        said = await look(engine, tid, "¿y ahora?")
        assert said.startswith("Veo 4 con fake/con-vista")
        [memory] = tmp_path.glob("fake-*.json")
        assert "(Con 3 imágenes.)" in memory.read_text(encoding="utf-8").encode().decode(
            "unicode_escape"
        )


@async_test
async def test_an_image_belongs_to_one_thread_and_can_be_sent_again_there(tmp_path):
    async with running_engine(tmp_path) as engine:
        one, two = await begin(engine, "uno"), await begin(engine, "dos")
        image, message = upload(engine), uuid.uuid4().hex
        first = engine.send(one, message, "mira", None, [image])
        assert engine.send(one, message, "mira", None, [image])["id"] == first["id"]
        with pytest.raises(Busy):
            engine.send(one, uuid.uuid4().hex, "otra", None, [image])
        await idle(engine, one)
        assert (await look(engine, one, "otra vez", image)).startswith("Veo 1")
        assert (await look(engine, one, "repetida", image, image)).startswith("Veo ")
        before = len(engine.store.page(two))
        for wrong in (image, "f" * 32):
            with pytest.raises(KeyError):
                engine.send(two, uuid.uuid4().hex, "mira", None, [wrong])
        assert len(engine.store.page(two)) == before
        assert engine.store.thread(two)["status"] == "idle"
        # A thread whose first message fails does not exist.
        with pytest.raises(KeyError):
            engine.open_thread("fake", "demo", uuid.uuid4().hex, "mira", images=[image])
        assert len(engine.store.threads()) == 2


@async_test
async def test_they_go_with_the_thread_and_the_unsent_ones_the_next_day(tmp_path, monkeypatch):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        await look(engine, tid, "mira", upload(engine))
        keep = upload(engine, PNG)
        await engine.delete(tid)
        assert not any(b"ZAFIRO" in path.read_bytes() for path in tmp_path.glob("chat.db*"))
        old = upload(engine)
        engine.store._db.execute("UPDATE images SET created_at=created_at-90000 WHERE id=?", (old,))
        # An older version deletes a thread and knows nothing of its images.
        orphan = upload(engine)
        engine.store._db.execute("UPDATE images SET thread_id='borrado' WHERE id=?", (orphan,))
        # Nobody has to ask for it.
        for _ in range(60):
            if engine.store.image(old) is None:
                break
            await asyncio.sleep(0.1)
        assert engine.store.image(old) is None and engine.store.image(orphan) is None
        engine.store.trim()
        assert engine.store.image(keep) == ("image/jpeg", PNG)
        assert not any(b"ZAFIRO" in path.read_bytes() for path in tmp_path.glob("chat.db*"))
        monkeypatch.setattr(sqlite_chat_store, "_ALL_IMAGES", len(PNG) + 10)
        with pytest.raises(NoRoom):
            upload(engine)


@async_test
async def test_a_database_from_before_opens(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        engine.store._db.execute("DROP TABLE images")
    engine = build_engine(tmp_path)
    assert engine.store.last_images(tid, 4) == []
    assert engine.store.image(upload(engine)) == ("image/jpeg", JPEG)
    engine.store.close()


def test_the_whole_way_through_kband(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.CRITICAL)
    with chat_world(tmp_path, monkeypatch) as world:
        http = world.http

        def post(data: bytes, kind: str = "image/jpeg", **options) -> httpx.Response:
            headers = {"Content-Type": kind}
            return http.post("/api/chat/images", content=data, headers=headers, **options)

        assert http.get("/api/chat/meta").json()["agents"][0]["images"] is True
        image = post(PNG).json()["id"]
        shown = http.get(f"/api/chat/images/{image}")
        # What it is, whatever it was said to be.
        assert (shown.content, shown.headers["content-type"]) == (PNG, "image/png")
        assert shown.headers["cache-control"] == "no-store"
        assert shown.headers["x-content-type-options"] == "nosniff"
        assert post(b"RIFF\0\0\0\0WEBPVP8 ").status_code == 201

        # Not an image, too big, from another page, or without a session.
        for wrong in (b"", b"<svg onload=alert(1)>", b"GIF89a", b"RIFF\0\0\0\0WAVE"):
            assert post(wrong).status_code == 415
        assert post(PNG, "text/plain").status_code == 415
        assert post(PNG, "application/json").status_code == 415
        for size in (chat_service.MAX_IMAGE + 1, 3_000_000):
            assert post(JPEG.ljust(size, b"x")).status_code == 413
        assert post(JPEG.ljust(chat_service.MAX_IMAGE, b"x")).status_code == 201
        for method, path in [("POST", "images"), ("GET", f"images/{image}")]:
            assert httpx.request(method, f"{http.base_url}/api/chat/{path}").status_code == 401
        assert http.get(f"/api/chat/images/{'f' * 32}").status_code == 404
        assert http.get("/api/chat/images/..%2Fmeta").status_code == 404

        body = {"agent": "fake", "repo": "demo", "client_id": uuid.uuid4().hex, "text": " "}
        assert http.post("/api/chat/threads", json=body).status_code == 422
        tid = http.post("/api/chat/threads", json=body | {"images": [image]}).json()["id"]
        page = wait_idle(http, "/api/chat", tid)
        assert page["items"][0]["data"]["images"] == [image]
        said = [item["body"] for item in page["items"] if item["kind"] == "text"]
        assert said[-1].startswith("Veo 1 con fake/con-vista: image/png")

        path = f"/api/chat/threads/{tid}/messages"
        for images in (["f" * 32], [image] * 5, ["../x"]):
            again = {"client_id": uuid.uuid4().hex, "text": "mira", "images": images}
            assert http.post(path, json=again).status_code == 422
        assert http.delete(f"/api/chat/threads/{tid}").status_code == 204
        assert http.get(f"/api/chat/images/{image}").status_code == 404

        monkeypatch.setattr(sqlite_chat_store, "_ALL_IMAGES", 10)
        full = post(PNG)
        assert (full.status_code, "Borra algún hilo" in full.json()["detail"]) == (409, True)


def model(image: bool, cost: float = 0, tools: bool = True) -> dict:
    return {
        "capabilities": {"input": {"image": image}, "toolcall": tools},
        "cost": {"input": cost, "output": cost},
    }


def test_which_model_looks_at_them():
    models = {
        "opencode/big-pickle": model(False),
        "opencode/raro": model(True),
        "opencode/sin-manos": model(True, tools=False),
        "opencode/mimo-v2.6-flash-free": model(True),
        "opencode/muse-ember-1.1-free": model(True),
        "anthropic/de-pago": model(True, cost=3),
    }
    assert _pick(models, "opencode/big-pickle") == "opencode/muse-ember-1.1-free"
    # The one the person chose, if it can.
    assert _pick(models, "anthropic/de-pago") == "anthropic/de-pago"
    # Nothing that costs money is used without asking, and an unknown free one is better than none.
    left = {name: models[name] for name in ("opencode/sin-manos", "opencode/raro")}
    assert _pick(left, "opencode/big-pickle") == "opencode/raro"
    del left["opencode/raro"]
    assert _pick(left, "opencode/big-pickle") is None
    assert _pick(left | {"anthropic/de-pago": model(True, cost=3)}, "") is None
    assert _pick({}, "opencode/big-pickle") is None
    assert _pick({"a/b": {}}, "a/b") is None
    # With a variant it is still the one the person chose.
    assert _pick(models, "anthropic/de-pago/high") == "anthropic/de-pago/high"
    half = model(True) | {"cost": {"input": 0, "output": 2}}
    odd = {"a/a": {"capabilities": None}, "a/b": {"capabilities": {"input": None}}, "a/c": half}
    odd |= {"a/d": model(True) | {"cost": None}}
    assert _pick(odd, "") is None
    assert _pick(odd | {"a/e": model(True)}, "") == "a/e"


def test_what_opencode_says_of_its_models():
    text = 'aviso\nopencode/uno\n{\n  "cost": {"input": 0}\n}\nopencode/roto\n{ mal\na/dos\n{}\n'
    assert _models(text) == {"opencode/uno": {"cost": {"input": 0}}, "a/dos": {}}


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bwrap")
@async_test
async def test_asking_opencode_for_its_models_does_not_last_for_ever(tmp_path, monkeypatch):
    binary = tmp_path / "opencode"
    known = json.dumps(model(True))
    binary.write_text(f"#!/bin/sh\necho opencode/uno\necho '{known}'\n")
    binary.chmod(0o755)
    agent = opencode_agent(binary, tmp_path / "home", tmp_path / "no")
    assert await agent.sees("otro/ciego") == "opencode/uno"
    binary.write_text("#!/bin/sh\nsleep 60\n")
    monkeypatch.setattr(chat_agents, "_MODELS_TIMEOUT", 0.3)
    started = time.monotonic()
    assert await agent.sees("otro/ciego") is None
    assert time.monotonic() - started < 5


@async_test
async def test_a_big_image_does_not_hold_back_the_rest(tmp_path):
    async with running_engine(tmp_path) as engine:
        started = time.monotonic()
        images = [upload(engine, JPEG.ljust(1_500_000, b"x")) for _ in range(4)]
        assert time.monotonic() - started < 1
        tid = await begin(engine, "hola")
        assert (await look(engine, tid, "mira", *images)).startswith("Veo 4")
