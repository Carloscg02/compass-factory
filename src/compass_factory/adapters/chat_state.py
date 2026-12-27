"""Messages to the chat carry what kband knows about the projects at that moment.

The chat service knows nothing about tasks: kband writes this text and hands it over with each
message. It must never be the reason why a message is not sent.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from compass_factory.adapters.chat_budget import ChatBudget
from compass_factory.adapters.chat_proxy import ChatLink, ask_service
from compass_factory.core.backlog import BacklogService
from compass_factory.core.call_budget import balance
from compass_factory.core.chat import GENERAL, MAX_IMAGES, clean
from compass_factory.core.chat_draft import MAX_TITLE
from compass_factory.core.models import FactoryConfig, TaskRecord, TaskRetryDiagnostics, TaskStatus
from compass_factory.core.project_state import project_state, task_state

log = logging.getLogger(__name__)

ThreadId = Annotated[str, PathParam(pattern=r"^[0-9a-f]{32}$")]
ClientId = Annotated[str, Field(min_length=8, max_length=64)]
_TaskId = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
_MAX_TEXT = 60_000  # A guard: every part is already bounded.
_DAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


class Asked(BaseModel):
    """What every message has. Anything else the browser sends is dropped."""

    client_id: ClientId
    text: str = Field(max_length=20_000)
    images: list[ThreadId] = Field(default=[], max_length=MAX_IMAGES)
    # The browser's, so that the agent speaks of hours as the person sees them.
    time_zone: str = Field("UTC", max_length=64)

    def message(self) -> dict[str, Any]:
        return self.model_dump(exclude={"time_zone"})


class _Now(BaseModel):
    client_id: ClientId
    time_zone: str = Field("UTC", max_length=64)


class Opening(Asked):
    agent: str
    options: dict[str, str] = Field(default={}, max_length=8)
    works: bool = False
    # When to ask the same again. The service knows what is valid.
    schedule: dict[str, Any] | None = Field(None, max_length=8)


class _NewThread(Opening):
    repo: str


class _NewTaskThread(Opening):
    pass


@dataclass(frozen=True, slots=True)
class StateSource:
    """Where kband's own data comes from."""

    store: Any
    backlog: BacklogService
    config: FactoryConfig
    repos: Callable[[], dict[str, Path]]
    diagnose: Callable[[TaskRecord], TaskRetryDiagnostics]
    diff: Callable[[TaskRecord], str | None]

    @property
    def budget(self) -> ChatBudget:
        return ChatBudget(self.store, self.config.budget)

    def alias(self, repo_path: str) -> str:
        path = Path(repo_path)
        for name, known in self.repos().items():
            if path in (known, known.resolve()) or path.resolve() == known.resolve():
                return name
        return path.name

    def read(self, zone_name: str = "UTC", task_id: str | None = None) -> dict[str, Any]:
        """The state to send. What cannot be read is said: an older one must not look current."""
        zone = _zone(zone_name)
        projects = _attempt(lambda: self._projects(zone), None)
        text = projects or (
            "kband no ha podido leer ahora el estado de los proyectos. Si tienes uno anterior,"
            " puede haber cambiado: dilo si te preguntan por él."
        )
        if task_id:
            unread = "kband no ha podido leer ahora la tarea de la que trata esta conversación."
            text += "\n\n" + _attempt(lambda: self._task(task_id, zone), unread)
        now = datetime.now(zone)
        at = f"{now:%H:%M} del {_DAYS[now.weekday()]} {now:%d-%m-%Y}"
        return {"text": clean(text)[:_MAX_TEXT], "at": at, "unread": projects is None}

    def _projects(self, zone: tzinfo) -> str:
        tasks = [
            task
            for status in TaskStatus
            if status != TaskStatus.CANCELLED
            for task in self.store.list_tasks(status, limit=100_000, order_by_updated=True)
        ]
        items = self.backlog.list_items()
        return project_state(tasks, items, self._calls(""), self.alias, zone)

    def _calls(self, owner: str) -> dict[str, Any] | None:
        return _attempt(lambda: balance(self.store, owner, self.config.budget), None)

    def _task(self, task_id: str, zone: tzinfo) -> str:
        task = self.store.get_task(task_id)
        if task is None:
            return "La tarea de la que trata esta conversación ya no existe en kband."
        ended = task.status in (TaskStatus.FAILED, TaskStatus.CANCELLED)
        return task_state(
            task,
            self.store.list_step_runs(task_id),
            _attempt(lambda: self.store.list_audit_reports(task_id), []),
            _attempt(lambda: self.diagnose(task), None) if ended else None,
            self._calls(task_id),
            _attempt(lambda: self.diff(task), None),
            self.alias(task.repo_path),
            zone,
        )


def _attempt[T](read: Callable[[], T], otherwise: T) -> T:
    """Nothing about the state may stop a message."""
    try:
        return read()
    except Exception:
        log.exception("part of the state for the chat could not be read")
        return otherwise


def _zone(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except (LookupError, ValueError, OSError):
        return UTC


def build_state_router(
    link: ChatLink | None, authenticate: Callable[..., Any], source: StateSource
) -> APIRouter:
    router = APIRouter(prefix="/api/chat", dependencies=[Depends(authenticate)])

    def service(method: str, path: str, body: Any = None) -> Any:
        if link is None:
            raise HTTPException(404, "No existe.")
        return ask_service(link, method, path, body)

    @router.get("/budget")
    def budget() -> Any:
        return source.budget.balance(service)

    @router.post("/threads", status_code=201)
    def new_thread(body: _NewThread) -> Any:
        # A thread about no project knows nothing of them: it is for anything else.
        state = source.read(body.time_zone) if body.repo != GENERAL else None
        given = body.message() | {"state": state}
        return source.budget.pay(
            service, body.agent, lambda paid: service("POST", "threads", given | paid)
        )

    @router.post("/threads/{thread_id}/messages", status_code=202)
    def send(thread_id: ThreadId, body: Asked) -> Any:
        thread = service("GET", f"threads/{thread_id}?limit=1")["thread"]
        state = None
        if thread["repo"] != GENERAL:
            state = source.read(body.time_zone, (thread["about"] or {}).get("task_id"))
        given = body.message() | {"state": state}
        return source.budget.pay(
            service,
            thread["agent"],
            lambda paid: service("POST", f"threads/{thread_id}/messages", given | paid),
        )

    @router.post("/threads/{thread_id}/now", status_code=202)
    def do_now(thread_id: ThreadId, body: _Now) -> Any:
        """What a thread repeats, without waiting for its time."""
        thread = service("GET", f"threads/{thread_id}?limit=1")["thread"]
        state = None
        if thread["repo"] != GENERAL:
            state = source.read(body.time_zone, (thread["about"] or {}).get("task_id"))
        given = {"client_id": body.client_id, "state": state}
        return source.budget.pay(
            service,
            thread["agent"],
            lambda paid: service("POST", f"threads/{thread_id}/now", given | paid),
        )

    @router.get("/tasks/{task_id}/threads")
    def task_threads(task_id: _TaskId) -> Any:
        return service("GET", f"tasks/{task_id}/threads")

    @router.post("/tasks/{task_id}/threads", status_code=201)
    def discuss(task_id: _TaskId, body: _NewTaskThread) -> Any:
        task = source.store.get_task(task_id)
        if task is None:
            raise HTTPException(404, "La tarea ya no existe.")
        given = {
            "repo": source.alias(task.repo_path),
            "title": task.title[:MAX_TITLE],
            "state": source.read(body.time_zone, task_id),
        }
        given |= body.message()
        return source.budget.pay(
            service,
            body.agent,
            lambda paid: service("POST", f"tasks/{task_id}/threads", given | paid),
        )

    return router
