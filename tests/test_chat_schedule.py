"""Threads that ask the same again when it is their time (spec 61)."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
import uuid
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from support.chat import (
    FAST,
    TOKEN,
    ask,
    async_test,
    bodies,
    build_engine,
    chat_world,
    idle,
    open_thread,
    running_engine,
    until,
    wait_idle,
)

from compass_factory.adapters.chat_schedule import Schedules
from compass_factory.adapters.chat_service import create_chat_app
from compass_factory.adapters.sqlite_chat_store import SqliteChatStore
from compass_factory.core.chat import GENERAL, Busy, CannotRepeat, ChatLimits, NotDue
from compass_factory.core.chat_schedule import again, errand, in_words, next_time, planned
from compass_factory.ports.chat import AgentError

MADRID = "Europe/Madrid"
DAILY = {"every": "day", "at": "07:00", "day": 0, "zone": MADRID, "paused": False}


def at(text: str, zone: str = MADRID) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(zone)).timestamp()


def said(when: float, zone: str = MADRID) -> str:
    return datetime.fromtimestamp(when, ZoneInfo(zone)).strftime("%Y-%m-%d %H:%M")


@pytest.mark.parametrize(
    ("change", "after", "expected"),
    [
        ({}, "2026-12-27 06:59", "2026-12-27 07:00"),
        ({}, "2026-12-27 07:00", "2026-12-28 07:00"),  # Never the same one twice.
        ({"every": "weekdays"}, "2026-12-25 08:00", "2026-12-28 07:00"),
        ({"every": "week", "day": 6}, "2026-12-27 07:00", "2027-01-03 07:00"),
        ({"every": "week", "day": 2}, "2026-12-27 07:00", "2026-12-30 07:00"),
        ({"every": "hour", "at": "00:15"}, "2026-12-27 23:15", "2026-12-28 00:15"),
        ({"every": "hour", "at": "00:15"}, "2026-12-27 10:14", "2026-12-27 10:15"),
        # The night in which the clock goes from 02:00 to 03:00, and the one in which it repeats.
        ({"at": "02:30"}, "2027-03-28 01:00", "2027-03-28 03:30"),
        ({"at": "07:00"}, "2027-03-27 07:00", "2027-03-28 07:00"),
        ({"at": "02:30"}, "2026-10-25 02:30", "2026-10-26 02:30"),
        ({"every": "hour", "at": "00:30"}, "2027-03-28 01:30", "2027-03-28 03:30"),
    ],
)
def test_the_next_time_is_the_one_of_the_clock_of_the_person(change, after, expected):
    assert said(next_time(DAILY | change, at(after))) == expected


def test_half_hour_zones_and_unknown_ones():
    rule = DAILY | {"every": "hour", "at": "00:10", "zone": "Asia/Kolkata"}
    after = at("2026-12-27 10:20", "Asia/Kolkata")
    assert said(next_time(rule, after), "Asia/Kolkata") == "2026-12-27 11:10"
    for wrong in ("Nada/Nadie", "../etc/passwd", ""):
        with pytest.raises(ValueError):
            next_time(DAILY | {"zone": wrong}, after)


def test_paused_has_no_next_time_and_the_agent_knows_the_day():
    assert planned(None, 0) is None
    assert planned(DAILY | {"paused": True}, 0)["next_at"] is None
    told = errand(DAILY | {"text": "Resume."}, at("2026-12-27 07:00"))
    assert "07:00 del domingo 27-12-2026" in told and told.endswith("\n\nResume.")


def make_due(engine, thread_id: str, ago: float = 5) -> float:
    """As if its time had just come. Two times of the same second are the same one."""
    due = time.time() - ago
    engine.store.plan(thread_id, engine.store.thread(thread_id)["schedule"] | {"next_at": due})
    return due


def told_to(engine, tid: str, home) -> list[str]:
    """Everything the agent has been sent in the session of a thread."""
    session = engine.store.thread(tid)["session_id"]
    return json.loads((home / f"fake-{session}.json").read_text())


def open_daily(engine, text: str = "recuerda", repo: str = "demo") -> str:
    given = ("fake", repo, uuid.uuid4().hex, text)
    return engine.open_thread(*given, repeat=dict(DAILY))["id"]


def users(engine, tid: str) -> list:
    return [item for item in engine.store.page(tid) if item["kind"] == "user"]


@async_test
async def test_it_waits_for_its_time_and_is_done_once_each_time(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_daily(engine)
        # Nobody has been asked: it only says what was arranged.
        thread = engine.store.thread(tid)
        assert (thread["status"], thread["session_id"], engine.live) == ("idle", None, {})
        asked, note = engine.store.page(tid)
        rule = thread["schedule"]
        assert asked["body"] == rule["text"] == "recuerda" and asked["data"] == {"arranged": True}
        assert note["data"] == {
            "reason": "arranged",
            "schedule": {key: rule[key] for key in ("every", "at", "day", "zone", "next_at")},
        }
        assert rule["next_at"] > time.time() and engine.due() == []
        due = make_due(engine, tid)
        assert [thread["id"] for thread in engine.due()] == [tid]
        item = engine.run(tid, due)
        assert item["body"] == "recuerda" and item["data"]["scheduled"]
        assert engine.due() == []  # The next time was written down with the message.
        await idle(engine, tid)
        first = engine.store.thread(tid)["session_id"]
        assert engine.run(tid, due)["id"] == item["id"]
        with pytest.raises(NotDue):
            engine.run(tid, due - 1)
        due = make_due(engine, tid, 2)
        engine.run(tid, due)
        await idle(engine, tid)
        # A new session, with what was said before and without a word about having forgotten it.
        assert engine.store.thread(tid)["session_id"] != first
        told = told_to(engine, tid, tmp_path)
        assert len(told) == 1 and "historial" in told[0] and "tarea periódica" in told[0]
        # And the first message does not look like a question that nobody answered.
        assert "[usuario]\n(Al programar la tarea periódica.)\nrecuerda" in told[0]
        assert len([i for i in engine.store.page(tid) if i["kind"] == "note"]) == 1
        assert len(users(engine, tid)) == 3
        # And what the person writes later goes on with that one.
        assert "tarea periódica" in bodies(await ask(engine, tid, "recuerda"))[-1]
        assert len([i for i in engine.store.page(tid) if i["kind"] == "note"]) == 1


@async_test
async def test_until_it_is_done_it_says_what_will_be(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_daily(engine)
        rule = engine.store.thread(tid)["schedule"]
        changed = rule | {"at": "23:59", "text": "Otra cosa"}
        saved = engine.repeat(tid, changed)["schedule"]
        asked, note = engine.store.page(tid)
        assert asked["body"] == "Otra cosa" and asked["data"] == {"arranged": True}
        when = note["data"]["schedule"]
        assert (when["at"], when["next_at"]) == ("23:59", saved["next_at"]) and "text" not in when
        engine.repeat(tid, changed | {"paused": True})
        assert engine.store.page(tid)[-1]["data"]["schedule"]["next_at"] is None
        engine.repeat(tid, None)
        assert engine.store.page(tid)[-1]["data"] == {"reason": "arranged", "schedule": None}
        engine.repeat(tid, rule)
        # Nobody had taken part yet, so nobody has forgotten anything.
        engine.send(tid, uuid.uuid4().hex, "Más corta")
        await idle(engine, tid)
        assert "(Al programar la tarea periódica.)" in told_to(engine, tid, tmp_path)[-1]
        notes = [i["data"]["reason"] for i in engine.store.page(tid) if i["kind"] == "note"]
        assert notes == ["arranged"]
        # What has already been is not written again.
        before = [(i["id"], i["rev"]) for i in engine.store.page(tid)]
        engine.repeat(tid, changed)
        assert [(i["id"], i["rev"]) for i in engine.store.page(tid)] == before


@async_test
async def test_it_is_arranged_once_and_with_no_room_for_another_answer(tmp_path):
    async with running_engine(tmp_path, replace(FAST, max_live=1)) as engine:
        busy = open_thread(engine, "cuelga")
        given = ("fake", "demo", uuid.uuid4().hex, "recuerda")
        made = [engine.open_thread(*given, repeat=dict(DAILY))["id"] for _ in range(2)]
        assert made[0] == made[1] and len(engine.store.page(made[0])) == 2
        engine.cancel(busy)
        await idle(engine, busy)


@async_test
async def test_it_is_done_before_its_time_when_the_person_asks(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_daily(engine)
        planned_for = engine.store.thread(tid)["schedule"]["next_at"]
        key = uuid.uuid4().hex
        item = engine.do_now(tid, key)
        with pytest.raises(Busy):
            engine.do_now(tid, uuid.uuid4().hex)
        await idle(engine, tid)
        assert engine.do_now(tid, key)["id"] == item["id"]
        assert item["data"]["scheduled"] and len(users(engine, tid)) == 2
        assert told_to(engine, tid, tmp_path)[-1].endswith("recuerda")
        assert engine.store.thread(tid)["schedule"]["next_at"] == planned_for
        # It takes the place of the one that had come, and of a second try.
        rule = engine.store.thread(tid)["schedule"]
        engine.store.plan(tid, rule | {"next_at": time.time() - 5, "retry": True})
        engine.do_now(tid, uuid.uuid4().hex)
        await idle(engine, tid)
        assert engine.store.thread(tid)["schedule"] == rule and engine.due() == []
        # In pause it is done, and it goes on in pause.
        engine.repeat(tid, rule | {"paused": True})
        engine.do_now(tid, uuid.uuid4().hex)
        await idle(engine, tid)
        assert engine.store.thread(tid)["schedule"]["next_at"] is None
        engine.repeat(tid, None)
        assert engine.do_now(tid, key)["id"] == item["id"]  # It had arrived.
        with pytest.raises(CannotRepeat):
            engine.do_now(tid, uuid.uuid4().hex)
        engine.repeat(tid, rule)
        engine._update_thread(tid, work={"copy": "", "pr": ""})
        with pytest.raises(CannotRepeat):
            engine.do_now(tid, uuid.uuid4().hex)


@async_test
async def test_it_waits_while_there_is_no_room(tmp_path):
    limits = ChatLimits(max_live=1, idle_close=60, silence_timeout=30, flush=0.01)
    async with running_engine(tmp_path, limits) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        make_due(engine, tid)
        other = engine.open_thread("fake", "demo", uuid.uuid4().hex, "eco 50 10")["id"]
        assert engine.due() == []
        await idle(engine, other)
        assert [thread["id"] for thread in engine.due()] == [tid]


@async_test
async def test_all_are_given_while_there_is_room(tmp_path):
    async with running_engine(tmp_path) as engine:  # With room for two.
        first, second = open_daily(engine), open_daily(engine)
        await idle(engine, first)
        await idle(engine, second)
        third = open_daily(engine)
        await idle(engine, third)
        for tid in (second, first, third):
            make_due(engine, tid)
        assert [thread["id"] for thread in engine.due()] == [second, first, third]
        # The one that is answering to the person waits, and another takes its place.
        engine.send(second, uuid.uuid4().hex, "eco 50 10")
        assert [thread["id"] for thread in engine.due()] == [first, third]
        await idle(engine, second)


def test_the_service_says_that_it_cannot_be_now(tmp_path):
    app = create_chat_app(lambda: build_engine(tmp_path), TOKEN)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
        body = {
            "agent": "fake",
            "repo": "demo",
            "client_id": uuid.uuid4().hex,
            "text": "eco 100 20",
        }
        rule = {key: DAILY[key] for key in ("every", "at", "day", "zone")}
        made = http.post("/api/threads", json=body | {"schedule": rule}).json()
        due, now = made["schedule"]["next_at"], f"/api/threads/{made['id']}/now"
        assert http.post(now, json={"client_id": uuid.uuid4().hex}).status_code == 202
        assert http.post(now, json={"client_id": uuid.uuid4().hex}).status_code == 409
        path = f"/api/threads/{made['id']}/run"
        assert http.post(path, json={"due": due}).status_code == 423
        assert http.post(path, json={"due": due + 1}).status_code == 404


@async_test
async def test_a_time_that_was_missed_is_told_and_the_next_one_goes_on(tmp_path):
    told = []

    async def notice(thread, ok):
        told.append((thread["id"], ok))

    async with running_engine(tmp_path) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        engine.on_unseen = notice
        due = make_due(engine, tid)
        engine.missed(tid, due, "Sin cuenta.")
        note = engine.store.last_note(tid, "missed")
        assert note["data"]["detail"] == "Sin cuenta."
        assert engine.store.thread(tid)["schedule"]["next_at"] > time.time()
        await until(lambda: told == [(tid, False)])
        with pytest.raises(NotDue):
            engine.missed(tid, due, "Otra vez.")


@async_test
async def test_the_agent_always_knows_that_it_is_repeated_by_kband(tmp_path):
    """It said that it could not do it: nobody had told it that it was already arranged."""
    async with running_engine(tmp_path) as engine:
        tid = open_daily(engine, "Dame una noticia cada día a esta hora")
        engine.do_now(tid, uuid.uuid4().hex)
        await idle(engine, tid)
        engine.send(tid, uuid.uuid4().hex, "Más corta")
        await idle(engine, tid)
        first, later = told_to(engine, tid, tmp_path)
        when = f"cada día a las {DAILY['at']}"
        assert (
            "no los repitas" in first
            and "kband ya tiene programada" in first
            and when in first
            and "Son las" in first
        )
        assert first.endswith("Dame una noticia cada día a esta hora")
        assert "tarea periódica programada" in later and when in later
        assert later.endswith("Más corta") and "opciones del hilo" in later
        # What the person sees is what was written.
        said = ["Dame una noticia cada día a esta hora"] * 2 + ["Más corta"]
        assert [i["body"] for i in users(engine, tid)] == said
        engine.repeat(tid, None)
        engine.send(tid, uuid.uuid4().hex, "Y ahora")
        await idle(engine, tid)
        assert told_to(engine, tid, tmp_path)[-1] == "Y ahora"


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"every": "hour"}, "cada hora, en el minuto 05"),
        ({"every": "weekdays"}, "de lunes a viernes a las 07:05"),
        ({"every": "week", "day": 2}, "cada miércoles a las 07:05"),
    ],
)
def test_when_it_repeats_is_said_in_words(change, words):
    assert words in in_words(DAILY | {"at": "07:05"} | change)


@async_test
@pytest.mark.parametrize("text", ["cuelga", "muere"])
async def test_what_fails_is_tried_once_more_and_only_then_told(tmp_path, text):
    told = []

    async def notice(thread, ok):
        told.append(ok)

    limits = replace(FAST, silence_timeout=0.3, seen_grace=0.01)
    async with running_engine(tmp_path, limits) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        engine.on_unseen = notice
        engine.repeat(tid, engine.store.thread(tid)["schedule"] | {"text": text})
        engine.run(tid, make_due(engine, tid))
        await idle(engine, tid)
        end, rule = engine.store.page(tid)[-1], engine.store.thread(tid)["schedule"]
        assert end["status"] == "failed" and end["data"]["retry"]
        assert rule["retry"] and 50 < rule["next_at"] - time.time() <= 60
        await asyncio.sleep(0.1)
        assert told == []

        engine.run(tid, make_due(engine, tid, 2))
        await idle(engine, tid)
        items, rule = engine.store.page(tid), engine.store.thread(tid)["schedule"]
        assert [i["data"].get("retry") for i in items if i["kind"] == "user"] == [None, None, True]
        assert "retry" not in items[-1]["data"] and "retry" not in rule
        assert rule["next_at"] > time.time()
        await until(lambda: told == [False])


@async_test
async def test_there_is_no_second_try_when_it_is_stopped_or_no_longer_wanted(tmp_path):
    async with running_engine(tmp_path, replace(FAST, silence_timeout=0.5)) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        rule = engine.store.thread(tid)["schedule"] | {"text": "cuelga"}
        engine.repeat(tid, rule)
        engine.run(tid, make_due(engine, tid))
        await until(lambda: engine.live)
        engine.cancel(tid)
        await idle(engine, tid)
        assert engine.store.page(tid)[-1]["data"]["reason"] == "cancelled"
        assert "retry" not in engine.store.thread(tid)["schedule"]
        for ago, change in ((50, rule | {"paused": True}), (90, None)):
            engine.repeat(tid, rule)
            engine.run(tid, make_due(engine, tid, ago))
            engine.repeat(tid, change)
            await idle(engine, tid)
            assert engine.store.page(tid)[-1]["data"]["reason"] == "silent"
            assert "retry" not in engine.store.page(tid)[-1]["data"]
            assert (engine.store.thread(tid)["schedule"] or {}).get("next_at") is None
        # What the person writes is not sent again by itself.
        engine.repeat(tid, rule)
        engine.send(tid, uuid.uuid4().hex, "cuelga")
        await idle(engine, tid)
        assert engine.store.page(tid)[-1]["data"]["reason"] == "silent"
        assert "retry" not in engine.store.page(tid)[-1]["data"]


def listen(engine) -> list[bool]:
    told = []

    async def notice(thread, ok):
        told.append(ok)

    engine.on_unseen = notice
    return told


@async_test
async def test_a_change_while_it_waits_keeps_the_second_try_and_there_is_no_third(tmp_path):
    limits = replace(FAST, silence_timeout=0.3, seen_grace=0.01)
    async with running_engine(tmp_path, limits) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        told = listen(engine)
        rule = engine.store.thread(tid)["schedule"] | {"text": "cuelga"}
        engine.repeat(tid, rule)
        engine.run(tid, make_due(engine, tid))
        await idle(engine, tid)
        waiting = engine.store.thread(tid)["schedule"]
        # As it comes from the screen: with what the person chooses and nothing else.
        chosen = {key: rule[key] for key in DAILY}
        kept = engine.repeat(tid, chosen | {"text": "cuelga ya"})["schedule"]
        assert kept == waiting | {"text": "cuelga ya"}
        # Also when its time has come and there is no room.
        due = make_due(engine, tid, 2)
        kept = engine.repeat(tid, chosen | {"text": "cuelga"})["schedule"]
        assert (kept["next_at"], kept["retry"]) == (due, True)
        assert told == []
        engine.run(tid, due)
        await idle(engine, tid)
        assert "retry" not in engine.store.page(tid)[-1]["data"]
        await until(lambda: told == [False])
        left = engine.store.thread(tid)["schedule"]
        assert not {"retry", "untold"} & set(left)

        # Another time is another thing: it is that one that counts.
        engine.store.plan(tid, waiting)
        assert "retry" not in engine.repeat(tid, rule | {"at": "23:59"})["schedule"]


@async_test
@pytest.mark.parametrize("clean", [True, False])
async def test_a_second_try_cut_by_a_restart_is_told_on_coming_back(tmp_path, clean):
    limits = replace(FAST, seen_grace=0.01)
    engine = build_engine(tmp_path, limits)
    await engine.start()
    tid = open_daily(engine)
    await idle(engine, tid)
    rule = engine.store.thread(tid)["schedule"] | {"text": "cuelga", "retry": True}
    engine.store.plan(tid, rule)
    engine.run(tid, make_due(engine, tid))
    await until(lambda: engine.live)
    if clean:
        await asyncio.sleep(0.2)
        engine.repeat(tid, {key: rule[key] for key in DAILY} | {"text": "otra", "paused": True})
    await engine.stop()
    engine.store.close()
    for expected in ([False], []):  # Once.
        engine = build_engine(tmp_path, limits)
        await engine.start()
        told = listen(engine)  # In this order, as the service does.
        await asyncio.sleep(0.2)
        assert told == expected
        assert engine.store.page(tid)[-1]["data"]["reason"] == "server_restart"
        left = engine.store.thread(tid)["schedule"]
        assert left["next_at"] is None if clean else left["next_at"] > time.time()
        await engine.stop()
        engine.store.close()


@async_test
async def test_what_would_fail_again_is_told_at_once(tmp_path, monkeypatch):
    async with running_engine(tmp_path, replace(FAST, seen_grace=0.01)) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        told = listen(engine)

        async def refuse(*_):
            raise AgentError("Authentication required")

        monkeypatch.setattr(engine, "_start_agent", refuse)
        engine.run(tid, make_due(engine, tid))
        await idle(engine, tid)
        data = engine.store.page(tid)[-1]["data"]
        assert "no tiene una cuenta" in data["detail"] and "retry" not in data
        await until(lambda: told == [False])


@async_test
async def test_an_image_alone_is_still_a_question_in_a_thread_that_repeats(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        engine.send(tid, uuid.uuid4().hex, "")
        await idle(engine, tid)
        assert told_to(engine, tid, tmp_path)[-1].endswith(
            "Mira la imagen y di qué ves y qué harías."
        )


def test_a_second_try_does_not_go_past_the_next_time():
    rule = DAILY | {"next_at": 1000.0}
    assert again(rule, 939.5)["next_at"] == 999.0
    assert again(rule, 940.0) is None and again(rule | {"retry": True}, 0) is None


@async_test
async def test_what_repeats_only_reads(tmp_path):
    async with running_engine(tmp_path) as engine:
        with pytest.raises(CannotRepeat):
            engine.open_thread(
                "fake", "demo", uuid.uuid4().hex, "x", works=True, repeat=dict(DAILY)
            )
        assert engine.store.threads() == []
        tid = open_daily(engine)
        await idle(engine, tid)
        with pytest.raises(CannotRepeat):
            await engine.let_work(tid)
        engine.repeat(tid, None)
        assert engine.store.thread(tid)["schedule"] is None
        await engine.let_work(tid)
        with pytest.raises(CannotRepeat):
            engine.repeat(tid, DAILY | {"text": "x"})


@async_test
async def test_one_that_an_older_service_let_work_is_not_done(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        due = make_due(engine, tid)
        engine._update_thread(tid, work={"copy": "", "pr": ""})
        with pytest.raises(CannotRepeat):
            engine.run(tid, due)


@async_test
async def test_a_change_of_the_text_does_not_lose_the_time_that_had_come(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        due = make_due(engine, tid)
        rule = engine.store.thread(tid)["schedule"]
        assert engine.repeat(tid, rule | {"text": "Otra cosa"})["schedule"]["next_at"] == due
        assert engine.repeat(tid, rule | {"at": "03:33"})["schedule"]["next_at"] > time.time()
        make_due(engine, tid)
        assert engine.repeat(tid, rule | {"paused": True})["schedule"]["next_at"] is None


@async_test
async def test_a_clock_that_goes_back_does_not_leave_it_due_for_ever(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        due = engine.store.thread(tid)["schedule"]["next_at"]  # Still ahead, by this clock.
        done = engine.run(tid, due)
        await idle(engine, tid)
        rule = engine.store.thread(tid)["schedule"]
        assert rule["next_at"] > due
        engine.store.plan(tid, rule | {"next_at": due})
        assert engine.run(tid, due)["id"] == done["id"]
        assert engine.store.thread(tid)["schedule"]["next_at"] > due
        engine.store.plan(tid, rule | {"next_at": due})
        engine.missed(tid, due, "Sin cuenta.")
        assert engine.store.thread(tid)["schedule"]["next_at"] > due


@async_test
async def test_it_survives_a_restart_and_goes_with_its_thread(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        # Several days off: it is done once.
        engine.store.plan(tid, engine.store.thread(tid)["schedule"] | {"next_at": 1000.0})
    async with running_engine(tmp_path) as engine:
        (waiting,) = engine.due()
        engine.run(tid, waiting["schedule"]["next_at"])
        await idle(engine, tid)
        assert engine.due() == []
        make_due(engine, tid)
        await engine.delete(tid)
        assert engine.due() == []


def test_a_database_of_before_gets_its_column(tmp_path):
    store = SqliteChatStore(tmp_path / "chat.db")
    store.create_thread("fake", "demo", "Uno")
    store.close()
    with sqlite3.connect(tmp_path / "chat.db") as db:
        db.execute("ALTER TABLE threads DROP COLUMN schedule")
    store = SqliteChatStore(tmp_path / "chat.db")
    assert store.threads()[0]["schedule"] is None and store.due(time.time()) == []
    store.close()


# -- through kband ------------------------------------------------------------------------------


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(Schedules.__init__, "__defaults__", (0.05,))
    with chat_world(tmp_path, monkeypatch) as made:
        yield made


def new(world, **more) -> str:
    rule = {key: DAILY[key] for key in ("every", "at", "day", "zone")}
    body = {"agent": "fake", "repo": "demo", "client_id": uuid.uuid4().hex, "text": "recuerda"}
    made = world.http.post("/api/chat/threads", json=body | {"schedule": rule} | more)
    assert made.status_code == 201, made.text
    wait_idle(world.http, "/api/chat", made.json()["id"])
    return made.json()["id"]


def let_it_come(world, tid: str) -> None:
    """The engine lives in another thread, and SQLite in its own: from outside, as a clock."""
    with sqlite3.connect(world.engine.store._path) as db:
        db.execute(
            "UPDATE threads SET schedule=json_set(schedule,'$.next_at',?) WHERE id=?",
            (time.time() - 1, tid),
        )


def wait_items(world, tid: str, wanted) -> list:
    deadline = time.monotonic() + 15
    while True:
        page = world.http.get(f"/api/chat/threads/{tid}").json()
        if page["thread"]["status"] == "idle" and wanted(page["items"]):
            return page["items"]
        assert time.monotonic() < deadline, page["items"]
        time.sleep(0.05)


def test_kband_sends_it_with_the_state_of_the_projects(world, tmp_path):
    assert world.http.get("/api/chat/meta").json()["schedules"] is True
    tid = new(world)
    general = new(world, repo=GENERAL)
    let_it_come(world, tid)
    let_it_come(world, general)

    def twice(items: list) -> bool:
        return len([i for i in items if i["kind"] == "user"]) == 2

    def last(tid: str, home) -> str:
        wait_items(world, tid, twice)
        # The engine has its own thread: its database is read here with another connection.
        with sqlite3.connect(world.engine.store._path) as db:
            (session,) = db.execute("SELECT session_id FROM threads WHERE id=?", (tid,)).fetchone()
        return json.loads((home / f"fake-{session}.json").read_text())[-1]

    answer = last(tid, tmp_path)
    assert "Estado de kband" in answer and "tarea periódica" in answer
    alone = last(general, tmp_path / "general" / "fake")
    assert "Estado de kband" not in alone and "tarea periódica" in alone
    time.sleep(0.3)  # Several more looks: nothing else is sent.
    assert twice(world.http.get(f"/api/chat/threads/{tid}").json()["items"])


def test_an_agent_that_is_not_there_is_told_in_the_thread(world):
    tid = new(world)
    world.engine.closed.add("fake")
    let_it_come(world, tid)
    items = wait_items(world, tid, lambda items: items[-1]["data"].get("reason") == "missed")
    assert items[-1]["data"]["reason"] == "missed" and "ya no está" in items[-1]["data"]["detail"]
    assert len([i for i in items if i["kind"] == "user"]) == 1


def test_it_is_changed_paused_and_taken_away_from_the_browser(world):
    tid, path = new(world), "/api/chat/threads"
    rule = DAILY | {"text": "Otra cosa", "every": "week", "day": 4}
    changed = world.http.post(f"{path}/{tid}/schedule", json=rule).json()
    assert changed["schedule"]["text"] == "Otra cosa" and changed["schedule"]["next_at"]
    listed = world.http.get(path).json()[0]["schedule"]
    assert listed["every"] == "week" and listed["day"] == 4
    paused = world.http.post(f"{path}/{tid}/schedule", json=rule | {"paused": True}).json()
    assert paused["schedule"]["next_at"] is None
    assert world.http.patch(f"{path}/{tid}", json={"works": True}).status_code == 422
    assert world.http.delete(f"{path}/{tid}/schedule").json()["schedule"] is None


@pytest.mark.parametrize(
    "wrong",
    [
        {"every": "minute"},
        {"at": "24:00"},
        {"at": "7:00"},
        {"day": 7},
        {"zone": "Nada/Nadie"},
        {"text": "  "},
        {"text": "x" * 20_001},
    ],
)
def test_what_makes_no_sense_is_refused(world, wrong):
    tid = new(world, schedule=None)
    given = DAILY | {"text": "Algo"} | wrong
    assert world.http.post(f"/api/chat/threads/{tid}/schedule", json=given).status_code == 422
    assert world.http.get("/api/chat/threads").json()[0]["schedule"] is None


def test_the_person_does_it_without_waiting(world, tmp_path):
    assert world.http.get("/api/chat/meta").json()["waits"] is True
    tid, body = new(world), {"client_id": uuid.uuid4().hex, "time_zone": MADRID}
    path = f"/api/chat/threads/{tid}/now"
    done = world.http.post(path, json=body)
    assert done.status_code == 202 and done.json()["data"]["scheduled"]
    items = wait_items(world, tid, lambda items: items[-1]["kind"] == "end")
    assert world.http.post(path, json=body).json()["id"] == done.json()["id"]
    assert [i["kind"] for i in items if i["kind"] in ("user", "end")] == ["user", "user", "end"]
    with sqlite3.connect(world.engine.store._path) as db:
        (session,) = db.execute("SELECT session_id FROM threads WHERE id=?", (tid,)).fetchone()
    told = json.loads((tmp_path / f"fake-{session}.json").read_text())[-1]
    assert "Estado de kband" in told and "tarea periódica" in told
    world.http.delete(f"/api/chat/threads/{tid}/schedule")
    again = {"client_id": uuid.uuid4().hex}
    assert world.http.post(path, json=again).status_code == 409
    world.http.delete(f"/api/chat/threads/{tid}")
    assert world.http.post(path, json=again).status_code == 404


def test_the_browser_cannot_run_it_nor_open_one_that_works(world):
    tid = new(world)
    for path in (f"threads/{tid}/run", f"threads/{tid}/missed"):
        assert world.http.post(f"/api/chat/{path}", json={"due": 1}).status_code == 404
    assert world.http.get("/api/chat/schedules/due").status_code == 404
    body = {"agent": "fake", "repo": "demo", "client_id": uuid.uuid4().hex, "text": "x"}
    rule = {key: DAILY[key] for key in ("every", "at", "day", "zone")}
    works = body | {"schedule": rule, "works": True}
    assert world.http.post("/api/chat/threads", json=works).status_code == 422
