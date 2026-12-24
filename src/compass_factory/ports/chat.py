"""Contracts between the chat engine and what it stores in and talks to."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Collection
from contextlib import AbstractContextManager
from typing import Any, Protocol

Row = dict[str, Any]
UpdateHandler = Callable[[str, Row], None]
PermissionHandler = Callable[[Row], Awaitable[str | None]]


class AgentError(Exception):
    """The agent answered a request with an error."""


class AgentExited(Exception):
    """The agent process ended, or never started, while something was waiting for it."""


class StoreError(Exception):
    """A change could not be saved. Nothing of it was kept."""


class AgentProcessPort(Protocol):
    """A running agent that speaks the Agent Client Protocol."""

    capabilities: Row

    @property
    def pid(self) -> int | None: ...

    @property
    def alive(self) -> bool: ...

    async def start(self) -> None: ...

    async def request(self, method: str, params: Row, *, timeout: float) -> Row: ...

    def call(self, method: str, params: Row) -> asyncio.Future[Any]: ...

    def notify(self, method: str, params: Row) -> None: ...

    async def close(self) -> None: ...


class ChatStorePort(Protocol):
    """Threads and messages. Every change takes the next global revision."""

    @property
    def rev(self) -> int: ...

    def create_thread(self, agent: str, repo: str, title: str) -> Row: ...

    def thread(self, thread_id: str) -> Row | None: ...

    def threads(self, item_id: str | None = None, kind: str = "card") -> list[Row]: ...

    def link(self, thread_id: str, relation: str, about: Row) -> None: ...

    def about_context(self, thread_id: str) -> str: ...

    def update_thread(self, thread_id: str, **fields: Any) -> Row: ...

    def rename(self, thread_id: str, title: str) -> Row: ...

    def delete_thread(self, thread_id: str) -> None: ...

    def trim(self) -> bool: ...

    def leftovers(self) -> list[tuple[str, str]]: ...

    def drop_leftover(self, agent: str, session_id: str) -> None: ...

    def devices(self) -> list[tuple[str, str]]: ...

    def add_device(self, endpoint: str, contact: str) -> None: ...

    def drop_device(self, endpoint: str) -> None: ...

    def search(self, text: str) -> list[Row]: ...

    def add_item(
        self,
        thread_id: str,
        kind: str,
        *,
        body: str = "",
        data: Row | None = None,
        status: str = "done",
        client_id: str | None = None,
    ) -> Row: ...

    def item(self, item_id: str) -> Row: ...

    def last_note(self, thread_id: str, reason: str) -> Row | None: ...

    def append(self, item_id: str, text: str) -> int: ...

    def update_item(
        self, item_id: str, *, status: str | None = None, data: Row | None = None
    ) -> Row: ...

    def by_client_id(self, client_id: str) -> Row | None: ...

    def page(self, thread_id: str, *, before: int | None = None, limit: int = 60) -> list[Row]: ...

    def changed_since(self, thread_id: str, rev: int) -> list[Row]: ...

    def transcript(self, thread_id: str, max_chars: int) -> str: ...

    def transaction(self) -> AbstractContextManager[None]: ...

    def recover(self, reason: str, active: Collection[str] = ()) -> list[str]: ...

    def close(self) -> None: ...
