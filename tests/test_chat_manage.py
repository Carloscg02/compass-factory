"""Finding, renaming and deleting threads (spec 51)."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
import time
import uuid
from dataclasses import replace

import httpx
import pytest
from support.chat import (
    FAST,
    StreamClient,
    ask,
    async_test,
    begin,
    build_engine,
    chat_world,
    open_thread,
    running_engine,
    until,
    wait_idle,
)

from compass_factory.adapters import sqlite_chat_store
from compass_factory.adapters.chat_service import stream
from compass_factory.core.chat import Busy

SOON = replace(FAST, idle_close=0.05)  # Tidies up at once.


def sessions(tmp_path) -> int:
    return len(list(tmp_path.glob("fake-*.json")))


def found(engine, text: str) -> list[str]:
    return [thread["id"] for thread in engine.store.search(text)]


@async_test
async def test_search_ignores_case_and_accents_and_needs_every_word(tmp_path):
    async with running_engine(tmp_path) as engine:
        one = await begin(engine, "¿Dónde está la MIGRACIÓN?")
        two = await begin(engine, "hola")
        await ask(engine, two, "otra migración, la de pagos")
        assert found(engine, "migracion") == [two, one]
        assert found(engine, "  MIGRACIÓN   pagos ") == [two]
        # Each word can be in a different message, or in the title.
        assert found(engine, "hola pagos") == [two]
        assert found(engine, "migracion inexistente") == []
        assert found(engine, "") == found(engine, "   ") == []
        # Nothing in a search has a special meaning.
        assert found(engine, "%") == found(engine, "_") == found(engine, "'") == []


@async_test
async def test_search_shows_where_and_leaves_out_what_was_only_thought(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        store = engine.store
        long = "ß" * 90 + " antes de la\n\nPágina   ﬁnal " + "z" * 300
        store.add_item(tid, "text", body=long)
        store.add_item(tid, "thought", body="secretillo")
        store.add_item(tid, "tool", data={"title": "secretillo"})
        assert found(engine, "secretillo") == []
        before, hit, after = store.search("pagina")[0]["match"]
        assert (hit, before[0], before[-7:]) == ("Página", "…", " de la ")
        assert after.startswith(" ﬁnal zzz") and after.endswith("…") and len(after) < 130
        assert store.search("final")[0]["match"][1] == "ﬁnal"
        store.link(tid, "about", {"item_id": "bl-1", "title": "Copia de seguridad"})
        assert store.search("copia")[0]["match"] is None
        assert store.search("copia pagina")[0]["match"][1] == "Página"
        store.add_item(tid, "draft", body="Ficha con un cafe\u0301 dentro")
        assert store.search("cafe")[0]["match"] == ["Ficha con un ", "cafe\u0301", " dentro"]


@async_test
async def test_search_is_quick_with_years_of_messages(tmp_path):
    async with running_engine(tmp_path) as engine:
        store = engine.store
        with store.transaction():
            for n in range(300):
                tid = store.create_thread("fake", "demo", f"hilo {n}")["id"]
                for _ in range(10):
                    store.add_item(tid, "text", body="Una explicación de varias líneas. " * 100)
        started = time.monotonic()
        assert found(engine, "zafiro") == []
        assert time.monotonic() - started < 5
        assert len(found(engine, "explicacion")) == 50


@async_test
async def test_renaming_tells_the_other_screens_and_keeps_the_order(tmp_path):
    async with running_engine(tmp_path) as engine:
        old, new = await begin(engine, "uno"), await begin(engine, "dos")
        queue = engine.hub.subscribe(old)
        engine.rename(old, "Nombre útil")
        event = queue.get_nowait()
        assert (event["event"], event["data"]["title"]) == ("thread", "Nombre útil")
        assert [t["id"] for t in engine.store.threads()] == [new, old]
        # Also while it answers, and the answer does not bring the old name back.
        engine.send(old, uuid.uuid4().hex, "eco 20 5")
        engine.rename(old, "Otro")
        await until(lambda: engine.store.thread(old)["status"] == "idle")
        assert engine.store.thread(old)["title"] == "Otro"


@async_test
async def test_deleting_leaves_nothing_of_the_thread(tmp_path):
    async with running_engine(tmp_path, SOON) as engine:
        keep = await begin(engine, "la clave es TOPACIO")
        gone = await begin(engine, "la clave es ZAFIRO")
        engine.store.link(gone, "about", {"item_id": "bl-1", "title": "ZAFIRO", "context": "x"})
        await ask(engine, gone, "recuerda")
        await engine.delete(gone)
        assert engine.store.thread(gone) is None
        assert [t["id"] for t in engine.store.threads()] == [keep]
        assert engine.store.threads("bl-1") == []
        assert found(engine, "zafiro") == []
        assert gone not in engine.live
        for path in tmp_path.glob("chat.db*"):
            assert b"ZAFIRO" not in path.read_bytes(), path
        # Answers that grow leave copies of themselves in the file, also after a first deletion.
        for word in ("RUBI", "AMBAR"):
            other = await begin(engine, f"{word} " * 300)
            for _ in range(200):
                engine.store.append(engine.store.page(other)[-2]["id"], f"{word} " * 20)
            await ask(engine, keep, "eco 200 0")
            await engine.delete(other)
            for path in tmp_path.glob("chat.db*"):
                assert word.encode() not in path.read_bytes(), (word, path)
        # And the agent forgets it too, but not the other one.
        await until(lambda: engine.store.leftovers() == [])
        await until(lambda: sessions(tmp_path) == 1)
        assert "TOPACIO" in (await ask(engine, keep, "recuerda"))[-2]["body"]


@async_test
async def test_what_a_search_was_reading_is_emptied_later(tmp_path):
    async with running_engine(tmp_path, SOON) as engine:
        gone = await begin(engine, "la clave es ZAFIRO")
        reader = sqlite3.connect(tmp_path / "chat.db")
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM items").fetchone()
        started = time.monotonic()
        await engine.delete(gone)
        assert time.monotonic() - started < 1
        assert not engine.store.trim()
        reader.close()
        files = list(tmp_path.glob("chat.db*"))
        await until(lambda: not any(b"ZAFIRO" in path.read_bytes() for path in files))


@async_test
async def test_a_deletion_is_told_even_if_the_journal_cannot_be_emptied(tmp_path, caplog):
    caplog.set_level(logging.CRITICAL)
    async with running_engine(tmp_path) as engine:
        gone = await begin(engine, "hola")
        queue = engine.hub.subscribe(gone)
        engine.store.trim = lambda: 1 / 0
        await engine.delete(gone)
        assert queue.get_nowait()["event"] == "deleted"
        assert gone not in engine.live
        # A stream that was about to start just ends.
        assert [frame async for frame in stream(engine, gone, 0)] == []


@async_test
async def test_forgetting_gives_way_to_an_answer_and_survives_errors(tmp_path, caplog):
    caplog.set_level(logging.CRITICAL)
    async with running_engine(tmp_path, SOON) as engine:
        for text in ("uno", "dos", "tres"):
            await engine.delete(await begin(engine, text))
            await until(lambda: engine.store.leftovers() == [])
        keep = await begin(engine, "hola")
        for n in range(3):
            engine.store._write("INSERT INTO leftovers VALUES ('fake',?)", (f"s{n}",))
        real, during = engine.agents["fake"].forget, []

        async def forget(session_id: str) -> None:
            during.append(engine.busy)
            if len(during) == 1:
                engine.send(keep, uuid.uuid4().hex, "eco 100 5")
            await real(session_id)

        engine.agents["fake"] = replace(engine.agents["fake"], forget=forget)
        engine._sweep = True
        await until(lambda: engine.store.leftovers() == [])
        assert during == [False] * 3
        # The list cannot be read: idle agents are closed all the same.
        engine.store.leftovers = lambda: 1 / 0
        engine._sweep = True
        await until(lambda: keep not in engine.live and not engine._sweep)
        assert not engine._janitor.done()


@async_test
async def test_a_session_is_not_deleted_while_its_agent_is_ending(tmp_path):
    async with running_engine(tmp_path, SOON) as engine:
        tid = await begin(engine, "hola")
        process, order = engine._sessions[tid].process, []
        close, forget = process.close, engine.agents["fake"].forget

        async def slow() -> None:
            await asyncio.sleep(0.3)
            await close()
            order.append("closed")

        async def noted(session_id: str) -> None:
            order.append("forgotten")
            await forget(session_id)

        process.close = slow
        engine.agents["fake"] = replace(engine.agents["fake"], forget=noted)
        await engine.delete(tid)
        await until(lambda: len(order) == 2)
        assert order == ["closed", "forgotten"]


@async_test
async def test_a_thread_that_is_answering_is_not_deleted(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_thread(engine, "eco 500 10")
        with pytest.raises(Busy):
            await engine.delete(tid)
        engine.cancel(tid)
        await until(lambda: engine.store.thread(tid)["status"] == "idle")
        await engine.delete(tid)
        assert engine.store.threads() == []


@async_test
async def test_a_session_that_cannot_be_deleted_waits_for_the_next_start(tmp_path, caplog):
    async def broken(session_id: str) -> None:
        tries.append(session_id)
        raise RuntimeError("sin espacio")

    tries: list[str] = []
    caplog.set_level(logging.CRITICAL)
    async with running_engine(tmp_path, SOON) as engine:
        engine.agents["fake"] = replace(engine.agents["fake"], forget=broken)
        tid = await begin(engine, "hola")
        await engine.delete(tid)
        await until(lambda: tries)
        await asyncio.sleep(0.3)
        assert len(tries) == 1 and engine.store.threads() == []
    async with running_engine(tmp_path, SOON) as engine:
        await until(lambda: engine.store.leftovers() == [])
        assert sessions(tmp_path) == 0


@async_test
async def test_startup_sweep_does_not_duplicate_deletion_attempt(tmp_path, caplog):
    async def broken(session_id: str) -> None:
        tries.append(session_id)
        raise RuntimeError("sin espacio")

    tries: list[str] = []
    caplog.set_level(logging.CRITICAL)
    async with running_engine(tmp_path, SOON) as engine:
        engine.agents["fake"] = replace(engine.agents["fake"], forget=broken)
        await until(lambda: not engine._sweep)
        assert engine._sweeping is None
        tid = await begin(engine, "hola")
        await engine.delete(tid)
        # An empty snapshot taken before delete() must not race and call forget().
        await engine._forget_leftovers([])
        await until(lambda: tries)
        await asyncio.sleep(0.3)
        assert len(tries) == 1 and engine.store.threads() == []


@async_test
async def test_sessions_a_thread_stopped_using_are_deleted_too(tmp_path):
    async with running_engine(tmp_path, SOON) as engine:
        tid = await begin(engine, "la clave es ZAFIRO")
        await engine.release(tid)
        first = engine.store.thread(tid)["session_id"]
        # The agent never got this one: the next message starts another session.
        engine.send(tid, uuid.uuid4().hex, "esto no llega")
        engine.cancel(tid)
        await until(lambda: not (tmp_path / f"fake-{first}.json").exists())
        assert "ZAFIRO" in (await ask(engine, tid, "recuerda"))[-2]["body"]
        assert engine.store.leftovers() == []


@async_test
async def test_screens_that_slept_through_a_deletion_and_a_restart_miss_nothing(tmp_path):
    async with running_engine(tmp_path) as engine:
        keep, gone = await begin(engine, "hola"), await begin(engine, "eco 40 1")
        client = StreamClient()
        source = stream(engine, keep, 0)
        client.feed(await anext(source))
        await source.aclose()
        assert client.cursor == engine.store.rev
        await engine.delete(gone)
    async with running_engine(tmp_path) as engine:
        await ask(engine, keep, "eco 60 1")
        source = stream(engine, keep, client.cursor)
        client.feed(await anext(source))
        await source.aclose()
        assert list(client.items) == [item["id"] for item in engine.store.page(keep)]


class _NoRoom(sqlite3.Connection):
    def execute(self, sql, *values):
        if sql == "VACUUM":
            raise sqlite3.OperationalError("disk I/O error")
        return super().execute(sql, *values)


def without_vacuum(path, **options):
    return _NoRoom(path, **options)


@async_test
async def test_a_database_from_before_opens_and_its_threads_can_be_deleted(
    tmp_path, monkeypatch, caplog
):
    caplog.set_level(logging.CRITICAL)
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        for table in ("leftovers", "counter"):
            engine.store._db.execute(f"DROP TABLE {table}")
        # What the previous version left in the free space of the file.
        engine.store._db.execute("PRAGMA secure_delete=OFF")
        engine.store._db.execute("PRAGMA user_version=0")
        extra = engine.store.add_item(tid, "text", body="ZAFIRO " * 2_000)["id"]
        engine.store._db.execute("DELETE FROM items WHERE id=?", (extra,))
    assert b"ZAFIRO" in (tmp_path / "chat.db").read_bytes()
    # Without room to compact it the chat opens all the same, and it is done another day.
    with monkeypatch.context() as patch:
        patch.setattr(sqlite_chat_store.sqlite3, "connect", without_vacuum)
        build_engine(tmp_path).store.close()
    engine = build_engine(tmp_path)
    assert engine.store.trim() and b"ZAFIRO" not in (tmp_path / "chat.db").read_bytes()
    engine.store.delete_thread(tid)
    assert engine.store.threads() == [] and len(engine.store.leftovers()) == 1
    engine.store.close()


def test_the_whole_way_through_kband(tmp_path, monkeypatch):
    with chat_world(tmp_path, monkeypatch) as world:
        http = world.http
        body = {"agent": "fake", "repo": "demo", "client_id": uuid.uuid4().hex, "text": "hola"}
        tid = http.post("/api/chat/threads", json=body).json()["id"]
        path = f"/api/chat/threads/{tid}"
        wait_idle(http, "/api/chat", tid)

        assert http.patch(path, json={"title": "  Mi   nombre "}).json()["title"] == "Mi nombre"
        for title in ("", "   ", "x" * 81, "\u200b", "\0"):
            assert http.patch(path, json={"title": title}).status_code == 422
        headers = {"Content-Type": "application/json"}
        for method, where in [("PATCH", path), ("POST", "/api/chat/search")]:
            half = b'{"title": "Mi nombre \\ud83d", "text": "a\\ud83d"}'  # Half an emoji.
            answer = http.request(method, where, content=half, headers=headers)
            assert (answer.status_code, type(answer.json()["detail"])) == (422, str)
        [hit] = http.post("/api/chat/search", json={"text": "nombre"}).json()
        assert (hit["id"], hit["match"]) == (tid, None) and "session_id" not in hit
        [hit] = http.post("/api/chat/search", json={"text": "recibido"}).json()
        assert hit["match"] == ["", "Recibido", ": hola"]

        # Only with a session, and never from a form in another page.
        for method, where in [("PATCH", path), ("DELETE", path), ("POST", "/api/chat/search")]:
            assert httpx.request(method, f"{http.base_url}{where}").status_code == 401
        form = {"content": json.dumps({"title": "x"}), "headers": {"Content-Type": "text/plain"}}
        assert http.patch(path, **form).status_code == 415
        assert http.request("DELETE", "/api/chat/meta").status_code == 404
        # An address ends up in the logs: what is looked for never travels in one.
        assert http.get("/api/chat/search", params={"text": "hola"}).status_code == 404

        with http.stream("GET", f"{path}/events") as events:
            lines = events.iter_lines()
            next(lines)
            assert http.delete(path).status_code == 204
            assert "event: deleted" in list(lines)  # And the stream ends by itself.
        for answer in (http.get(path), http.get(f"{path}/events"), http.delete(path)):
            assert answer.status_code == 404
        assert http.get("/api/chat/threads").json() == []

        body["client_id"], body["text"] = uuid.uuid4().hex, "eco 500 10"
        busy = http.post("/api/chat/threads", json=body).json()["id"]
        refused = http.delete(f"/api/chat/threads/{busy}")
        assert (refused.status_code, "Detenlo" in refused.json()["detail"]) == (409, True)
        http.post(f"/api/chat/threads/{busy}/cancel", json={})
        wait_idle(http, "/api/chat", busy)


def test_a_long_search_does_not_hold_back_the_rest(tmp_path, monkeypatch):
    with chat_world(tmp_path, monkeypatch) as world:
        going, done = threading.Event(), threading.Event()

        def slow(text: str) -> list:
            going.set()
            assert done.wait(10)
            return []

        world.engine.store.search = slow
        search = threading.Thread(
            target=world.http.post, args=["/api/chat/search"], kwargs={"json": {"text": "x"}}
        )
        search.start()
        assert going.wait(5)
        assert world.http.get("/api/chat/threads", timeout=3).json() == []
        done.set()
        search.join()
