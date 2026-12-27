"""Threads that ask the same again when it is their time (spec 61)."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from support.chat import (
    TOKEN,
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

from compass_factory.adapters import chat_schedule
from compass_factory.adapters.chat_proxy import ChatLink
from compass_factory.adapters.chat_schedule import Schedules
from compass_factory.adapters.chat_service import create_chat_app
from compass_factory.adapters.sqlite_chat_store import SqliteChatStore
from compass_factory.core.chat import GENERAL, CannotRepeat, ChatLimits, NotDue
from compass_factory.core.chat_schedule import errand, next_time, planned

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


def make_due(engine, thread_id: str) -> float:
    """As if its time had just come."""
    due = time.time() - 5
    engine.store.plan(thread_id, engine.store.thread(thread_id)["schedule"] | {"next_at": due})
    return due


def told_to(engine, tid: str, home) -> list[str]:
    """Everything the agent has been sent in the session of a thread."""
    session = engine.store.thread(tid)["session_id"]
    return json.loads((home / f"fake-{session}.json").read_text())


def open_daily(engine, text: str = "recuerda", repo: str = "demo") -> str:
    given = ("fake", repo, uuid.uuid4().hex, text)
    return engine.open_thread(*given, repeat=dict(DAILY))["id"]


@async_test
async def test_it_is_done_at_once_and_then_once_each_time(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = open_daily(engine)
        await idle(engine, tid)
        assert engine.due() == []
        rule = engine.store.thread(tid)["schedule"]
        assert rule["text"] == "recuerda" and rule["next_at"] > time.time()
        first = engine.store.thread(tid)["session_id"]
        due = make_due(engine, tid)
        assert [thread["id"] for thread in engine.due()] == [tid]
        item = engine.run(tid, due)
        assert item["body"] == "recuerda" and item["data"]["scheduled"]
        assert engine.due() == []  # The next time was written down with the message.
        await idle(engine, tid)
        assert engine.run(tid, due)["id"] == item["id"]
        with pytest.raises(NotDue):
            engine.run(tid, due - 1)
        # A new session, with what was said before and without a word about having forgotten it.
        items = engine.store.page(tid)
        assert engine.store.thread(tid)["session_id"] != first
        told = told_to(engine, tid, tmp_path)
        assert len(told) == 1 and "historial" in told[0] and "tarea periódica" in told[0]
        assert not [i for i in items if i["kind"] == "note"]
        assert len([i for i in items if i["kind"] == "user"]) == 2
        # And what the person writes later goes on with that one.
        assert "tarea periódica" in bodies(await ask(engine, tid, "recuerda"))[-1]
        assert len([i for i in engine.store.page(tid) if i["kind"] == "note"]) == 0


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
async def test_no_more_are_given_than_can_be_answered(tmp_path):
    async with running_engine(tmp_path) as engine:  # With room for two.
        first, second = open_daily(engine), open_daily(engine)
        await idle(engine, first)
        await idle(engine, second)
        third = open_daily(engine)
        await idle(engine, third)
        for tid in (second, first, third):
            make_due(engine, tid)
        assert [thread["id"] for thread in engine.due()] == [second, first]
        # The one that is answering to the person waits, and another takes its place.
        engine.send(second, uuid.uuid4().hex, "eco 50 10")
        assert [thread["id"] for thread in engine.due()] == [first]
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
        due = made["schedule"]["next_at"]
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
    items = wait_items(world, tid, lambda items: items[-1]["kind"] == "note")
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


def test_the_browser_cannot_run_it_nor_open_one_that_works(world):
    tid = new(world)
    for path in (f"threads/{tid}/run", f"threads/{tid}/missed"):
        assert world.http.post(f"/api/chat/{path}", json={"due": 1}).status_code == 404
    assert world.http.get("/api/chat/schedules/due").status_code == 404
    body = {"agent": "fake", "repo": "demo", "client_id": uuid.uuid4().hex, "text": "x"}
    rule = {key: DAILY[key] for key in ("every", "at", "day", "zone")}
    works = body | {"schedule": rule, "works": True}
    assert world.http.post("/api/chat/threads", json=works).status_code == 422


# -- the one that sends -------------------------------------------------------------------------


def sender(monkeypatch, answers) -> tuple[Schedules, list]:
    asked: list = []

    def service(link, method, path, body=None):
        asked.append((method, path, body))
        answer = answers(path)
        if isinstance(answer, HTTPException):
            raise answer
        return answer

    monkeypatch.setattr(chat_schedule, "ask_service", service)
    budget = SimpleNamespace(pay=lambda service, agent, ask: ask({"charge": "c" * 32}))
    source = SimpleNamespace(read=lambda zone, task: {"text": task}, budget=budget)
    return Schedules(ChatLink("http://127.0.0.1:1", "x" * 32), source), asked


DUE = {
    "thread_id": "a" * 32,
    "agent": "x",
    "repo": "demo",
    "task_id": "t1",
    "zone": "UTC",
    "due": 5,
}


def test_it_carries_the_task_and_what_pays_for_it(monkeypatch):
    one, asked = sender(monkeypatch, lambda path: [DUE] if path == "schedules/due" else {})
    one.tick()
    body = {"due": 5, "state": {"text": "t1"}, "charge": "c" * 32}
    assert asked[1:] == [("POST", f"threads/{'a' * 32}/run", body)]


@pytest.mark.parametrize("status", [423, 404])
def test_what_cannot_be_now_is_left_alone(monkeypatch, status):
    refused = HTTPException(status, "no")
    one, asked = sender(monkeypatch, lambda p: [DUE] if p == "schedules/due" else refused)
    one.tick()
    assert [path for _, path, _ in asked] == ["schedules/due", f"threads/{'a' * 32}/run"]


def test_a_service_that_breaks_is_not_asked_for_ever(monkeypatch):
    """Each try may reserve a call of the month."""

    def answers(path):
        if path == "schedules/due":
            return [DUE]
        return HTTPException(503, "roto") if path.endswith("run") else None

    one, asked = sender(monkeypatch, answers)
    for _ in range(4):
        one.tick()
    assert len([path for _, path, _ in asked if path.endswith("run")]) == 3
    missed = [body for _, path, body in asked if path.endswith("missed")]
    assert len(missed) == 1 and missed[0]["due"] == 5 and not one._broken


def test_a_service_that_is_not_there_or_is_older_is_no_problem(monkeypatch):
    for status in (404, 503):
        one, asked = sender(monkeypatch, lambda path, status=status: HTTPException(status, "no"))
        one.tick()
        assert len(asked) == 1


def test_it_goes_on_after_an_error_and_stops_when_told(monkeypatch):
    seen = []

    def answers(path):
        seen.append(path)
        raise RuntimeError("raro")

    one, _ = sender(monkeypatch, answers)
    one._pause = 0.01
    one.start()
    deadline = time.monotonic() + 5
    while len(seen) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    one.stop()
    assert len(seen) >= 3 and not one._thread.is_alive()
