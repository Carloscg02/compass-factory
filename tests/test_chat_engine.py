"""Behaviour of a chat turn through the engine, against a scripted agent (CA-1, 2, 4, 5, 6)."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from dataclasses import replace

import pytest
from support.chat import (
    FAST,
    ask,
    async_test,
    begin,
    bodies,
    fake_agents,
    idle,
    open_thread,
    running_engine,
    until,
)

from compass_factory.core.chat import Busy, NoCapacity
from compass_factory.ports.chat import StoreError


@async_test
async def test_turn_is_streamed_and_kept(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "eco 20 1")
        items = engine.store.page(tid)
        assert [item["kind"] for item in items] == ["user", "text", "end"]
        assert items[1]["body"] == "".join(f"{n}·🙂 " for n in range(20))
        assert items[2]["data"]["reason"] == "end_turn"
        assert items[2]["data"]["tokens"] == 42
        thread = engine.store.thread(tid)
        assert (thread["title"], thread["repo"], thread["status"]) == ("eco 20 1", "demo", "idle")


@async_test
async def test_repeated_send_is_one_thread_and_one_message(tmp_path):
    async with running_engine(tmp_path) as engine:
        first = engine.open_thread("fake", "demo", "abre-hilo", "eco 5 1")
        assert engine.open_thread("fake", "demo", "abre-hilo", "eco 5 1")["id"] == first["id"]
        await idle(engine, first["id"])
        assert engine.open_thread("fake", "demo", "abre-hilo", "eco 5 1")["id"] == first["id"]
        assert len(engine.store.threads()) == 1

        sent = engine.send(first["id"], "mismo-envio", "eco 5 1")
        assert engine.send(first["id"], "mismo-envio", "eco 5 1")["id"] == sent["id"]
        await idle(engine, first["id"])
        assert engine.send(first["id"], "mismo-envio", "eco 5 1")["id"] == sent["id"]
        assert len(bodies(engine.store.page(first["id"]), "user")) == 2


@async_test
async def test_busy_thread_and_full_server(tmp_path):
    async with running_engine(tmp_path, replace(FAST, max_live=1)) as engine:
        one = open_thread(engine, "eco 500 10")
        with pytest.raises(Busy):
            engine.send(one, uuid.uuid4().hex, "otra")
        with pytest.raises(NoCapacity):
            open_thread(engine, "otra")
        assert len(engine.store.threads()) == 1
        engine.cancel(one)
        await idle(engine, one)
        # The idle process of the first thread gives up its slot.
        two = await begin(engine, "hola")
        assert bodies(engine.store.page(two)) == ["Recibido: hola"]
        assert list(engine.live) == [two]


@async_test
async def test_cancel_keeps_partial_answer(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_thread(engine, "eco 500 10")
        await until(lambda: "2·🙂" in "".join(bodies(engine.store.page(tid))))
        engine.cancel(tid)
        await idle(engine, tid, 3)
        items = engine.store.page(tid)
        assert items[-1]["data"]["reason"] == "cancelled"
        assert items[1]["body"].startswith("0·🙂 1·🙂")
        assert items[1]["status"] == "interrupted"


@async_test
async def test_agent_that_ignores_cancel_is_ended(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_thread(engine, "cuelga")
        await until(lambda: bodies(engine.store.page(tid)) == ["sigo aquí"])
        engine.cancel(tid)
        await idle(engine, tid, 4)
        assert engine.store.page(tid)[-1]["data"]["reason"] == "cancelled"
        assert bodies(await ask(engine, tid, "recuerda"))[-1] == "cuelga | recuerda"


@async_test
async def test_silent_agent_does_not_block_the_thread(tmp_path):
    async with running_engine(tmp_path, replace(FAST, silence_timeout=0.3)) as engine:
        tid = await begin(engine, "cuelga")
        end = engine.store.page(tid)[-1]
        assert (end["data"]["reason"], end["status"]) == ("silent", "failed")
        await until(lambda: engine.live == {})


@async_test
async def test_crash_mid_turn_then_resume(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "muere")
        items = engine.store.page(tid)
        assert bodies(items) == ["antes del corte"]
        assert items[-1]["data"]["reason"] == "agent_exited"
        assert bodies(await ask(engine, tid, "recuerda"))[-1] == "muere | recuerda"


@async_test
async def test_lost_session_continues_from_own_history(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "la clave es ZAFIRO")
        await engine.release(tid)
        for path in tmp_path.glob("fake-*.json"):
            path.unlink()
        items = await ask(engine, tid, "recuerda")
        assert "la clave es ZAFIRO" in bodies(items)[-1]
        assert bodies(items)[-1].count("recuerda") == 1
        assert "note" in [item["kind"] for item in items]
        # Only the first message of the new session carries the history.
        items = await ask(engine, tid, "recuerda")
        assert bodies(items)[-1].count("Continúas una conversación") == 1


@async_test
async def test_cancel_before_the_first_prompt_does_not_lose_the_history(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "la clave es ZAFIRO")
        await engine.release(tid)
        for path in tmp_path.glob("fake-*.json"):
            path.unlink()
        engine.send(tid, uuid.uuid4().hex, "esto no llega")
        engine.cancel(tid)
        await idle(engine, tid)
        await engine.release(tid)
        assert "la clave es ZAFIRO" in bodies(await ask(engine, tid, "recuerda"))[-1]


@async_test
async def test_server_restart_closes_the_turn_and_resumes(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_thread(engine, "eco 500 10")
        await until(lambda: bodies(engine.store.page(tid)) != [])
    async with running_engine(tmp_path) as engine:
        assert engine.store.page(tid)[-1]["data"]["reason"] == "server_restart"
        # A hard kill leaves the row as running; the next start closes it.
        engine.store.update_thread(tid, status="running")
        engine.store.add_item(tid, "text", body="a medias", status="open")
    async with running_engine(tmp_path) as engine:
        assert engine.store.thread(tid)["status"] == "idle"
        assert all(item["status"] != "open" for item in engine.store.page(tid))
        assert bodies(await ask(engine, tid, "recuerda"))[-1] == "eco 500 10 | recuerda"


@async_test
async def test_permissions_are_refused_and_raw_data_is_not_stored(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "permiso")
        items = engine.store.page(tid)
        tool = next(item for item in items if item["kind"] == "tool")
        assert tool["data"]["denied"] and tool["status"] == "failed"
        assert bodies(items)[-1] == "respuesta: no"
        items = await ask(engine, tid, "herramienta")
        assert [item["status"] for item in items if item["kind"] == "tool"][-1] == "done"
        dump = json.dumps(items)
        assert "no-guardar" not in dump and "example.com" not in dump


@async_test
async def test_idle_agent_is_closed(tmp_path):
    async with running_engine(tmp_path, replace(FAST, idle_close=0.2)) as engine:
        tid = await begin(engine, "hola")
        await until(lambda: engine.live == {})
        assert bodies(await ask(engine, tid, "recuerda"))[-1] == "hola | recuerda"


@async_test
async def test_agent_that_cannot_start_is_reported(tmp_path):
    async with running_engine(tmp_path) as engine:
        engine.agents["fake"] = replace(
            engine.agents["fake"],
            launch=lambda repo: engine_launch_of_missing_binary(tmp_path),
        )
        tid = await begin(engine, "hola")
        end = engine.store.page(tid)[-1]
        assert (end["data"]["reason"], end["status"]) == ("agent_exited", "failed")
        assert engine.live == {}


def engine_launch_of_missing_binary(tmp_path):
    from compass_factory.core.chat import Launch

    return Launch([str(tmp_path / "no-existe")], "/", {})


@async_test
async def test_split_or_broken_characters_do_not_break_the_chat(tmp_path):
    async with running_engine(tmp_path, replace(FAST, max_live=1)) as engine:
        tid = await begin(engine, "partido")
        items = engine.store.page(tid)
        assert bodies(items) == ["a🙂bc\ufffd", "fin\ufffd"]
        assert items[-1]["data"]["reason"] == "end_turn"
        assert engine.store.page(await begin(engine, "hola"))[-1]["status"] == "done"


@async_test
async def test_malformed_updates_are_skipped(tmp_path):
    async with running_engine(tmp_path) as engine:
        items = engine.store.page(await begin(engine, "raro"))
        assert bodies(items) == ["sigue"] and items[-1]["status"] == "done"


@pytest.mark.parametrize("failing", ["add_item", "append", "update_thread", "update_item"])
@async_test
async def test_a_storage_failure_does_not_block_the_chat(tmp_path, failing):
    limits = replace(FAST, max_live=1, idle_close=0.2)
    async with running_engine(tmp_path, limits) as engine:
        tid = open_thread(engine, "eco 60 10")
        await until(lambda: "2·🙂" in "".join(bodies(engine.store.page(tid))))
        original = getattr(engine.store, failing)

        def broken(*args, **kwargs):
            raise StoreError("database or disk is full")

        setattr(engine.store, failing, broken)
        await until(lambda: not engine.busy)
        setattr(engine.store, failing, original)
        # Nobody has to restart anything: the thread closes by itself and goes on.
        await idle(engine, tid)
        assert all(item["status"] != "open" for item in engine.store.page(tid))
        assert bodies(await ask(engine, tid, "hola"))[-1] == "Recibido: hola"


@async_test
async def test_a_half_saved_message_can_be_sent_again(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        original = engine.store.update_thread

        def broken(*args, **kwargs):
            raise StoreError("database or disk is full")

        engine.store.update_thread = broken
        with pytest.raises(StoreError):
            engine.send(tid, "mismo-envio", "otra")
        engine.store.update_thread = original
        assert engine.store.by_client_id("mismo-envio") is None
        engine.send(tid, "mismo-envio", "otra")
        await idle(engine, tid)
        assert bodies(engine.store.page(tid))[-1] == "Recibido: otra"


@async_test
async def test_stop_works_while_the_agent_is_starting(tmp_path):
    async with running_engine(tmp_path) as engine:
        engine.agents.update(fake_agents(tmp_path, start_delay=20))
        tid = open_thread(engine, "la clave es ZAFIRO")
        await until(lambda: engine.live.get(tid))
        engine.cancel(tid)
        await idle(engine, tid, 3)
        assert engine.store.page(tid)[-1]["data"]["reason"] == "cancelled"
        assert engine.live == {}
        # The agent never saw that message, but the thread shows it: it has to be told.
        engine.agents.update(fake_agents(tmp_path))
        assert "la clave es ZAFIRO" in bodies(await ask(engine, tid, "recuerda"))[-1]


@async_test
async def test_message_stopped_before_the_prompt_reaches_a_live_agent_later(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        engine.send(tid, uuid.uuid4().hex, "la clave es ZAFIRO")
        engine.cancel(tid)
        await idle(engine, tid)
        assert "la clave es ZAFIRO" in bodies(await ask(engine, tid, "recuerda"))[-1]


@async_test
async def test_an_error_while_stopping_counts_as_stopped(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_thread(engine, "error")
        await until(lambda: engine.store.thread(tid)["session_id"])
        engine.cancel(tid)
        await idle(engine, tid, 3)
        assert engine.store.page(tid)[-1]["data"]["reason"] == "cancelled"


@async_test
async def test_long_turns_end_but_working_agents_are_not_idle(tmp_path):
    limits = replace(FAST, idle_close=0.1, turn_timeout=1.2)
    async with running_engine(tmp_path, limits) as engine:
        assert engine.store.page(await begin(engine, "eco 40 20"))[-1]["status"] == "done"
        end = engine.store.page(await begin(engine, "eco 900 10"))[-1]
        assert (end["data"]["reason"], end["status"]) == ("too_long", "failed")


@async_test
async def test_a_known_thread_also_waits_for_a_free_agent(tmp_path):
    async with running_engine(tmp_path, replace(FAST, max_live=1)) as engine:
        old = await begin(engine, "hola")
        open_thread(engine, "eco 500 10")
        with pytest.raises(NoCapacity):
            engine.send(old, uuid.uuid4().hex, "otra")
        assert len(bodies(engine.store.page(old), "user")) == 1


@async_test
async def test_the_agent_unused_for_longest_gives_up_its_place(tmp_path):
    async with running_engine(tmp_path, replace(FAST, max_live=2)) as engine:
        first, second = await begin(engine, "uno"), await begin(engine, "dos")
        await ask(engine, first, "otra vez")
        third = await begin(engine, "tres")
        assert set(engine.live) == {first, third} and second not in engine.live


@async_test
async def test_a_client_that_does_not_read_is_dropped_not_waited_for(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        queue = engine.hub.subscribe(tid)
        for rev in range(queue.maxsize + 1):
            engine.hub.publish(tid, {"event": "delta", "rev": rev, "data": {}})
        assert engine.hub.listeners(tid) == 0
        assert queue.get_nowait() is None


@async_test
async def test_tool_paths_are_relative_to_the_repository(tmp_path):
    async with running_engine(tmp_path) as engine:
        items = engine.store.page(await begin(engine, "ruta"))
        data = next(item["data"] for item in items if item["kind"] == "tool")
        assert (data["title"], data["path"]) == ("src/a.py", "src/a.py")


@async_test
async def test_history_for_a_new_session_keeps_the_newest_part(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "viejo " + "x" * 200)
        await ask(engine, tid, "reciente")
        text = engine.store.transcript(tid, 120)
        assert "reciente" in text and "viejo" not in text and len(text) < 200


@async_test
async def test_an_answer_that_could_not_be_saved_whole_never_looks_finished(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_thread(engine, "eco 60 10")
        await until(lambda: "3·" in "".join(bodies(engine.store.page(tid))))
        engine.store._db.execute("PRAGMA query_only=ON")
        await asyncio.sleep(0.1)
        engine.store._db.execute("PRAGMA query_only=OFF")
        await idle(engine, tid)
        items = engine.store.page(tid)
        assert (items[-1]["status"], items[-1]["data"]["reason"]) == ("failed", "not_saved")
        # What is kept has no holes.
        kept = bodies(items)[-1]
        assert "".join(f"{n}·🙂 " for n in range(60)).startswith(kept)


def fail_once(engine, name, when):
    """Make a method of the store fail the first time ``when`` accepts its arguments."""
    original, failed = getattr(engine.store, name), []

    def method(*args, **fields):
        if not failed and when(*args):
            failed.append(True)
            raise StoreError("database is locked")
        return original(*args, **fields)

    setattr(engine.store, name, method)


@async_test
async def test_text_that_failed_to_be_saved_is_kept_if_the_disk_recovers(tmp_path):
    async with running_engine(tmp_path) as engine:
        fail_once(engine, "append", lambda _, text: "3·" in text)
        tid = await begin(engine, "eco 8 30")
        items = engine.store.page(tid)
        assert items[-1]["data"]["reason"] == "not_saved"
        assert "3·" in bodies(items)[-1]


@async_test
async def test_a_tool_that_could_not_be_saved_also_counts(tmp_path):
    async with running_engine(tmp_path) as engine:
        fail_once(engine, "add_item", lambda _, kind, *rest: kind == "tool")
        tid = await begin(engine, "herramienta")
        assert engine.store.page(tid)[-1]["data"]["reason"] == "not_saved"


@async_test
async def test_a_change_undone_halfway_gives_its_revision_back(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        before = engine.store.rev
        with pytest.raises(LookupError), engine.store.transaction():
            engine.store.update_thread(tid, status="running")
            raise LookupError
        assert engine.store.rev == before
        engine.store._db.execute("PRAGMA query_only=ON")
        with pytest.raises(StoreError):
            engine.store.update_thread(tid, status="idle")
        assert engine.store.rev == before
        engine.store._db.execute("PRAGMA query_only=OFF")


@async_test
async def test_revisions_never_run_ahead_of_what_is_saved(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        before = engine.store.rev
        engine.store._db.execute("PRAGMA query_only=ON")
        for _ in range(3):
            with pytest.raises(StoreError):
                engine.store.update_thread(tid, status="idle")
            with pytest.raises(StoreError):
                engine.send(tid, uuid.uuid4().hex, "otra")
        engine.store._db.execute("PRAGMA query_only=OFF")
        assert engine.store.rev == before


@async_test
async def test_a_turn_ends_once_even_if_closing_it_fails_halfway(tmp_path):
    async with running_engine(tmp_path, replace(FAST, idle_close=0.1)) as engine:
        tid = open_thread(engine, "eco 5 20")
        original = engine.store.update_thread

        def broken(*args, **fields):
            if fields.get("status") == "idle":
                raise StoreError("database or disk is full")
            return original(*args, **fields)

        engine.store.update_thread = broken
        await until(lambda: not engine.busy)
        engine.store.update_thread = original
        await idle(engine, tid)
        assert len([i for i in engine.store.page(tid) if i["kind"] == "end"]) == 1


@async_test
async def test_an_agent_out_of_steps_does_not_look_finished(tmp_path):
    async with running_engine(tmp_path) as engine:
        end = engine.store.page(await begin(engine, "pasos"))[-1]
        assert (end["status"], end["data"]["reason"]) == ("failed", "max_turn_requests")


@async_test
async def test_an_agent_that_ignores_being_told_to_end_is_killed(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "inmune")
        pid = engine.live[tid]
        await engine.release(tid)
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
