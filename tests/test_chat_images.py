"""Showing screenshots to the agent (spec 53)."""

from __future__ import annotations

import asyncio
import logging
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

from compass_factory.adapters import chat_service, sqlite_chat_store
from compass_factory.adapters.chat_agents import _models, _pick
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
        # Talking goes on without them.
        assert bodies(await ask(engine, tid, "hola"))[-1] == "Recibido: hola"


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


async def _one() -> str:
    return "fake/con-vista"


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
        engine.store.drop_unsent_images()
        assert engine.store.trim()
        assert engine.store.image(old) is None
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


def test_what_opencode_says_of_its_models():
    text = 'aviso\nopencode/uno\n{\n  "cost": {"input": 0}\n}\nopencode/roto\n{ mal\na/dos\n{}\n'
    assert _models(text) == {"opencode/uno": {"cost": {"input": 0}}, "a/dos": {}}


@async_test
async def test_a_big_image_does_not_hold_back_the_rest(tmp_path):
    async with running_engine(tmp_path) as engine:
        started = time.monotonic()
        images = [upload(engine, JPEG.ljust(1_500_000, b"x")) for _ in range(4)]
        assert time.monotonic() - started < 1
        tid = await begin(engine, "hola")
        assert (await look(engine, tid, "mira", *images)).startswith("Veo 4")
