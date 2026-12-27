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
_TRIES = 3  # When the service breaks: each try may have reserved a call.


class Schedules:
    def __init__(self, link: ChatLink, source: StateSource, pause: float = _PAUSE) -> None:
        self._service: Callable[..., Any] = lambda *given: ask_service(link, *given)
        self._source, self._pause = source, pause
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # How many times the service has broken with each one, by thread and time.
        self._broken: dict[tuple[str, float], int] = {}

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
            key = (one["thread_id"], one["due"])
            if self._broken.get(key, 0) >= _TRIES:
                self._miss(one, "El servicio de chat ha fallado varias veces.")
                continue
            try:
                self._send(one)
            except HTTPException as exc:
                if exc.status_code >= 500:
                    self._broken[key] = self._broken.get(key, 0) + 1
                elif exc.status_code not in (_NOT_NOW, _GONE):
                    self._miss(one, str(exc.detail))
            else:
                self._broken.pop(key, None)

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
            self._broken.pop((one["thread_id"], one["due"]), None)
