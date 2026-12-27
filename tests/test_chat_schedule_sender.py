"""The thread of kband that sends what is due, against a service that answers anything."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from compass_factory.adapters import chat_schedule
from compass_factory.adapters.chat_proxy import ChatLink
from compass_factory.adapters.chat_schedule import Schedules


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


@pytest.mark.parametrize("told", [True, False])
def test_one_that_breaks_does_not_stop_the_others(monkeypatch, told):
    """Whatever breaks, even when it cannot be told in its thread."""
    other = DUE | {"thread_id": "b" * 32}
    left = [DUE, other]

    def answers(path):
        if path == "schedules/due":
            return list(left)
        if path.endswith("missed"):
            if not told:
                return HTTPException(500, "roto")
            left.remove(DUE)
        elif "a" * 32 in path:
            raise OSError("la base no se puede escribir")
        elif other in left:
            left.remove(other)
        return None

    one, asked = sender(monkeypatch, answers)
    for _ in range(6):
        one.tick()
    paths = [path for _, path, _ in asked]
    assert paths.count(f"threads/{'b' * 32}/run") == 1
    assert paths.count(f"threads/{'a' * 32}/run") == 3
    assert paths.count(f"threads/{'a' * 32}/missed") == (1 if told else 3)


def test_not_now_neither_counts_nor_forgets(monkeypatch):
    status = iter([500, 423, 423, 423, 500, 423, 500, 500])

    def answers(path):
        if path == "schedules/due":
            return [DUE]
        return HTTPException(next(status), "no") if path.endswith("run") else None

    one, asked = sender(monkeypatch, answers)
    for _ in range(8):
        one.tick()
    assert [path.split("/")[-1] for _, path, _ in asked if path != "schedules/due"] == (
        ["run"] * 7 + ["missed"]
    )


def test_each_time_has_its_own_tries(monkeypatch):
    due = iter([5, 5, 6, 6, 6])

    def answers(path):
        if path == "schedules/due":
            return [DUE | {"due": next(due)}]
        return HTTPException(503, "roto")

    one, asked = sender(monkeypatch, answers)
    for _ in range(5):
        one.tick()
    assert len([path for _, path, _ in asked if path.endswith("run")]) == 5
