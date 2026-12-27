"""Sends the messages of the threads that repeat, when it is their time.

The chat service knows what is due and writes it down; kband has what each message carries: the
state of the projects and the reservation that pays for it. Asking twice is harmless: the service
takes each time once.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException

from compass_factory.adapters.chat_proxy import ChatLink, ask_service
from compass_factory.adapters.chat_state import StateSource
from compass_factory.core.chat import GENERAL

log = logging.getLogger(__name__)

_PAUSE = 30.0
_NOT_NOW = 423
_GONE = 404
_TRIES = 3  # When something breaks: each try may have reserved a call.


class Schedules:
    def __init__(self, link: ChatLink, source: StateSource, pause: float = _PAUSE) -> None:
        self._service: Callable[..., Any] = lambda *given: ask_service(link, *given)
        self._source, self._pause = source, pause
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # The time that has failed for each thread, and how often.
        self._broken: dict[str, tuple[float, int]] = {}

    def start(self) -> None:
        self._thread = threading.Thread(target=self._go_on, name="chat-schedules", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(5)

    def _go_on(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("the threads that repeat could not be looked at")
            self._stop.wait(self._pause)

    def tick(self) -> None:
        """Send what is due. What cannot be sent now stays due."""
        try:
            due = self._service("GET", "schedules/due")
        except HTTPException:
            return  # It is stopped, or of a version without them. Its own log says why.
        for one in due:
            if self._stop.is_set():
                return
            try:
                self._do(one)
            except Exception:  # The others do not wait for it.
                log.exception("a thread that repeats could not be sent")

    def _do(self, one: dict[str, Any]) -> None:
        thread_id = one["thread_id"]
        due, tries = self._broken.get(thread_id, (one["due"], 0))
        if due != one["due"]:
            tries = 0
        if tries >= _TRIES:
            return self._miss(one, "Ha fallado varias veces.")
        # Counted before, so that whatever breaks it counts.
        self._broken[thread_id] = (one["due"], tries + 1)
        try:
            self._send(one)
        except HTTPException as exc:
            if exc.status_code >= 500:
                return
            if exc.status_code not in (_NOT_NOW, _GONE):
                return self._miss(one, str(exc.detail))
            if tries:  # It has not broken this time, but it had.
                self._broken[thread_id] = (one["due"], tries)
                return
        self._broken.pop(thread_id, None)

    def _send(self, one: dict[str, Any]) -> None:
        state = None
        if one["repo"] != GENERAL:
            state = self._source.read(one["zone"], one["task_id"])
        given = {"due": one["due"], "state": state}
        path = f"threads/{one['thread_id']}/run"
        self._source.budget.pay(
            self._service, one["agent"], lambda paid: self._service("POST", path, given | paid)
        )

    def _miss(self, one: dict[str, Any], reason: str) -> None:
        """Leave it for the next time, and say so in the thread."""
        given = {"due": one["due"], "reason": reason[:500]}
        try:
            self._service("POST", f"threads/{one['thread_id']}/missed", given)
        except HTTPException:
            log.warning("a thread could not be told that its time was missed")
        else:
            self._broken.pop(one["thread_id"], None)
