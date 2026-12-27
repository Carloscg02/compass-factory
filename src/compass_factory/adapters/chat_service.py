"""HTTP surface of the chat service: a small REST API plus one resumable SSE stream per thread.

It runs apart from kband, only on loopback, and only answers whoever holds the shared token. The
browser never talks to it: kband checks the session and relays (see ``chat_proxy``).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import subprocess
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from compass_factory.adapters.acp_process import AcpProcess
from compass_factory.adapters.chat_login import Account, Logins
from compass_factory.adapters.chat_work import Copies
from compass_factory.adapters.sqlite_chat_store import SqliteChatStore
from compass_factory.adapters.web_push import WebPush, known_service
from compass_factory.core.chat import (
    GENERAL,
    MAX_IMAGES,
    Busy,
    CannotRepeat,
    CannotWork,
    ChatAgent,
    ChatEngine,
    ChatLimits,
    NoCapacity,
    NotDue,
    NotOffered,
    Unpaid,
)
from compass_factory.core.chat_schedule import zone_of
from compass_factory.ports.chat import AgentError, AgentExited, NoRoom, Row, WorkError

log = logging.getLogger(__name__)

KEEPALIVE = 15.0
MIN_TOKEN = 32
MAX_NUMBER = 2**53
MAX_CONTEXT = 120_000
ITEM_ID = r"^[A-Za-z0-9_-]{1,64}$"
ImageId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
MAX_IMAGE = 1_500_000
LOOPBACK = frozenset({"127.0.0.1", "::1"})


class _State(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_CONTEXT)
    at: str = Field(max_length=100)
    # The text only says that it could not be read.
    unread: bool = False


class _Message(BaseModel):
    client_id: str = Field(min_length=8, max_length=64)
    # Empty only when there are images.
    text: str = Field(max_length=20_000)
    images: list[ImageId] = Field(default=[], max_length=MAX_IMAGES)
    # The reservation of kband that pays for it, when the agent costs money.
    charge: ImageId | None = None
    # What kband knows about the projects. It comes from kband, never from the browser.
    state: _State | None = None


_Options = Annotated[dict[str, Annotated[str, Field(max_length=200)]], Field(max_length=8)]


class _Repeat(BaseModel):
    every: Literal["hour", "day", "weekdays", "week"]
    at: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    # Of the week, from Monday.
    day: int = Field(0, ge=0, le=6)
    zone: str = Field(max_length=64)

    @field_validator("zone")
    @classmethod
    def _known(cls, name: str) -> str:
        zone_of(name)
        return name


class _Schedule(_Repeat):
    text: str = Field(max_length=20_000)
    paused: bool = False


class _Run(BaseModel):
    due: float
    state: _State | None = None
    charge: ImageId | None = None


class _Now(BaseModel):
    client_id: str = Field(min_length=8, max_length=64)
    state: _State | None = None
    charge: ImageId | None = None


class _Missed(BaseModel):
    due: float
    reason: str = Field(max_length=500)


class _NewThread(_Message):
    agent: str
    repo: str
    options: _Options = {}
    # Whether its agent can change the code, in a copy.
    works: bool = False
    # And whether the same is asked again from time to time.
    schedule: _Repeat | None = None


class _NewCardThread(_NewThread):
    title: str = Field(max_length=500)
    context: str = Field(max_length=MAX_CONTEXT)


class _NewTaskThread(_NewThread):
    title: str = Field(max_length=500)


class _Card(BaseModel):
    title: str = Field(max_length=500)
    summary: str = Field(max_length=MAX_CONTEXT)
    priority: str = Field(max_length=2)
    details_md: str = Field(max_length=MAX_CONTEXT)


class _Draft(BaseModel):
    client_id: str = Field(min_length=8, max_length=64)
    mode: Literal["create", "update"]
    card: _Card | None = None
    base_rev: str = Field("", max_length=64)
    context: str = Field("", max_length=MAX_CONTEXT)
    charge: ImageId | None = None


class _Spent(BaseModel):
    charges: list[ImageId] = Field(max_length=100)


class _Search(BaseModel):
    text: str = Field(max_length=200)


class _Name(BaseModel):
    title: str = Field(max_length=80)


class _Allowed(BaseModel):
    works: Literal[True]


class _Delivered(BaseModel):
    copy_id: ImageId
    url: str = Field(max_length=500, pattern=r"^https?://\S+$")


class _Chosen(BaseModel):
    options: _Options


class _Code(BaseModel):
    # One line: it goes to the input of a program.
    code: str = Field(pattern=r"^[\x21-\x7e]{4,2000}$")


class _Woken(BaseModel):
    endpoint: str = Field(max_length=2_000)


class _Device(_Woken):
    # Apple wants somebody to write to: the address of this kband.
    contact: str = Field(max_length=300, pattern=r"^https?://[^\s]+$")
    enabled: bool = True
    test: bool = False


class _Saved(BaseModel):
    item_id: str = Field(pattern=ITEM_ID)
    title: str = Field(max_length=500)


async def _engine_of(request: Request) -> ChatEngine:
    return request.app.state.engine


_Engine = Annotated[ChatEngine, Depends(_engine_of)]


async def _thread_of(thread_id: str, engine: _Engine) -> Row:
    thread = engine.store.thread(thread_id)
    if thread is None:
        raise HTTPException(404, "Este hilo no existe.")
    return thread


async def _installed(name: str, request: Request) -> str:
    if name not in request.app.state.logins.accounts:
        raise HTTPException(404, "Este agente no está instalado.")
    return name


async def _release(engine: ChatEngine, agent: str) -> None:
    try:
        await engine.release_agent(agent)
    except Busy as exc:
        raise HTTPException(409, "Este agente está respondiendo. Detenlo antes.") from exc


_Installed = Annotated[str, Depends(_installed)]
_Revision = Annotated[int, Query(ge=0, le=MAX_NUMBER)]
_Thread = Annotated[Row, Depends(_thread_of)]
_ItemId = Annotated[str, PathParam(pattern=ITEM_ID)]


async def _proposal_of(draft_id: str, thread: _Thread, engine: _Engine) -> Row:
    item = engine.proposal(thread["id"], draft_id)
    if item is None:
        raise HTTPException(404, "Esta propuesta no existe o no está completa.")
    return item


_Proposal = Annotated[Row, Depends(_proposal_of)]


def build_chat_engine(
    data_dir: Path, agents: dict[str, ChatAgent], repos: dict[str, Path], limits: ChatLimits
) -> ChatEngine:
    log_path, blank = data_dir / "agent.log", data_dir / "blank"
    blank.mkdir(exist_ok=True)
    return ChatEngine(
        SqliteChatStore(data_dir / "chat.db"),
        agents,
        repos,
        lambda launch, on_update, on_permission: AcpProcess(
            launch, log_path, on_update, on_permission
        ),
        limits,
        Copies(data_dir / "work"),
        blank,
    )


def create_chat_app(
    build: Callable[[], ChatEngine],
    token: str,
    push_key: Path | None = None,
    accounts: dict[str, Account] | None = None,
) -> FastAPI:
    """Build the service. ``build`` runs inside the server loop, where SQLite is used.

    ``push_key`` is the file with the key that signs the notices; without it there are none.
    ``accounts`` are those that can be connected from the browser.
    """
    logins = Logins(accounts or {})

    if len(token) < MIN_TOKEN:
        raise ValueError(f"the chat token needs at least {MIN_TOKEN} characters")
    expected = f"Bearer {token}".encode()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = build()
        engine.connecting = logins.connecting
        await engine.start()
        app.state.engine, app.state.push = engine, None
        if push_key:
            try:
                app.state.push = WebPush(push_key, engine.store)
                engine.on_unseen = app.state.push.answered
            except (OSError, subprocess.SubprocessError):
                log.exception("this system cannot sign notices; the chat works without them")
        yield
        await logins.stop()
        await engine.stop()
        engine.store.close()

    app = FastAPI(title="kband chat", lifespan=lifespan, docs_url=None, openapi_url=None)
    app.state.logins = logins

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> Response:
        # The usual answer repeats what was sent, and half an emoji cannot even be written back.
        return JSONResponse({"detail": "Lo que has escrito no es válido."}, 422)

    @app.middleware("http")
    async def guard(request: Request, call_next: Any) -> Response:
        given = request.headers.get("authorization", "").encode()
        if request.url.path != "/api/health" and not hmac.compare_digest(given, expected):
            return JSONResponse({"detail": "No autorizado."}, 401)
        return await call_next(request)

    @app.get("/api/health")
    async def health() -> Row:
        return {"status": "ok"}

    @app.get("/api/meta")
    async def meta(engine: _Engine) -> Row:
        return {
            "agents": [
                {
                    "name": a.name,
                    "label": a.label,
                    "images": a.sees is not None,
                    "billed": a.billed(),
                    "works": engine.can_work(a.name),
                }
                for a in engine.agents.values()
                if engine.offers(a.name)
            ],
            "repos": sorted(engine.repos),
            # Whether there are threads about none of them.
            "general": engine.reads(GENERAL),
            "schedules": True,
            # What repeats waits for its time, and can be done before.
            "waits": True,
            "now": time.time(),
            "push_key": app.state.push.public_key if app.state.push else None,
        }

    @app.get("/api/agents/{name}/choices")
    async def choices(
        name: str, engine: _Engine, model: Annotated[str, Query(max_length=200)] = ""
    ) -> list[Row]:
        if not engine.offers(name):
            raise HTTPException(404, "Este agente no está disponible.")
        try:
            return await engine.choices(name, model)
        except (AgentError, AgentExited, OSError, RuntimeError) as exc:
            log.warning("%s did not say what can be chosen: %s", name, type(exc).__name__)
            raise HTTPException(409, "El agente no dice qué modelos tiene.") from exc

    async def check(engine: ChatEngine, agent: str, options: Row, new: Row) -> Row:
        try:
            return await engine.check(agent, options, new)
        except NotOffered as exc:
            raise HTTPException(422, "El agente ya no ofrece ese modelo. Elige otro.") from exc
        except (AgentError, AgentExited, OSError, RuntimeError) as exc:
            raise HTTPException(409, "El agente no dice qué modelos tiene.") from exc

    @app.get("/api/accounts")
    async def list_accounts() -> list[Row]:
        return logins.shown()

    @app.post("/api/accounts/{name}/login")
    async def login(name: _Installed, engine: _Engine) -> list[Row]:
        # What is running has the account of before, and could write it again.
        await _release(engine, name)
        await logins.start(name, lambda: engine.account_changed(name))
        return logins.shown()

    @app.post("/api/accounts/{name}/code")
    async def login_code(name: _Installed, body: _Code) -> list[Row]:
        if not logins.answer(name, body.code):
            raise HTTPException(409, "Este intento ya ha terminado. Empieza otra vez.")
        return logins.shown()

    @app.post("/api/accounts/{name}/stop")
    async def login_stop(name: _Installed) -> list[Row]:
        await logins.stop(name)
        return logins.shown()

    @app.delete("/api/accounts/{name}")
    async def disconnect(name: _Installed, engine: _Engine) -> list[Row]:
        if name in engine.closed:
            raise HTTPException(409, "Ya se está desconectando.")
        engine.closed.add(name)
        try:
            await _release(engine, name)
            try:
                await logins.disconnect(name)
            finally:
                engine.share_account(name)  # Neither in the copies.
        except OSError as exc:
            log.exception("something is left of the account of %s", name)
            detail = (
                f"No se ha podido borrar todo. Queda algo en {name}-home, en general/{name} o en"
                " work, en el servidor."
            )
            raise HTTPException(409, detail) from exc
        finally:
            engine.closed.discard(name)
        return logins.shown()

    @app.post("/api/devices", status_code=204)
    async def device(body: _Device) -> None:
        push = app.state.push
        if push is None or not known_service(body.endpoint):
            raise HTTPException(422, "Los avisos no están disponibles en este navegador.")
        if not body.enabled:
            push.disable(body.endpoint)
        elif not await push.enable(body.endpoint, body.contact, body.test):
            raise HTTPException(422, "El servicio de avisos de este dispositivo no los acepta.")

    @app.post("/api/notices")
    async def notices(body: _Woken) -> list[Row]:
        return app.state.push.take(body.endpoint) if app.state.push else []

    @app.post("/api/images", status_code=201)
    async def add_image(request: Request, engine: _Engine) -> Row:
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > MAX_IMAGE:
                raise HTTPException(413, "La imagen es demasiado grande.")
        kind = _image_type(bytes(data[:16]))
        if kind is None:
            raise HTTPException(415, "Solo se pueden adjuntar imágenes JPEG, PNG o WebP.")
        try:
            return {"id": engine.store.add_image(kind, bytes(data))}
        except NoRoom as exc:
            detail = "No caben más imágenes en el chat. Borra algún hilo que las tenga."
            raise HTTPException(409, detail) from exc

    @app.get("/api/images/{image_id}")
    async def image(
        image_id: Annotated[str, PathParam(pattern=r"^[0-9a-f]{32}$")], engine: _Engine
    ) -> Response:
        found = engine.store.image(image_id)
        if found is None:
            raise HTTPException(404, "Esta imagen ya no existe.")
        return Response(found[1], media_type=found[0])

    @app.post("/api/spent")
    async def spent(body: _Spent, engine: _Engine) -> dict[str, int]:
        return engine.store.spent(body.charges)

    @app.get("/api/threads")
    async def threads(engine: _Engine) -> list[Row]:
        return [_public(thread) for thread in engine.store.threads()]

    @app.post("/api/threads", status_code=201)
    async def new_thread(body: _NewThread, engine: _Engine) -> Row:
        return await _open(engine, body)

    @app.post("/api/search")
    async def search(body: _Search, engine: _Engine) -> list[Row]:
        # Apart from the loop: reading every message must not hold back an answer.
        return [_public(t) for t in await asyncio.to_thread(engine.store.search, body.text)]

    @app.get("/api/cards/{item_id}/threads")
    async def card_threads(item_id: _ItemId, engine: _Engine) -> list[Row]:
        return [_public(thread) for thread in engine.store.threads(item_id)]

    @app.post("/api/cards/{item_id}/threads", status_code=201)
    async def new_card_thread(item_id: _ItemId, body: _NewCardThread, engine: _Engine) -> Row:
        about = {"item_id": item_id, "title": body.title, "context": body.context}
        return await _open(engine, body, about)

    @app.get("/api/tasks/{task_id}/threads")
    async def task_threads(task_id: _ItemId, engine: _Engine) -> list[Row]:
        return [_public(thread) for thread in engine.store.threads(task_id, "task")]

    @app.post("/api/tasks/{task_id}/threads", status_code=201)
    async def new_task_thread(task_id: _ItemId, body: _NewTaskThread, engine: _Engine) -> Row:
        return await _open(engine, body, {"task_id": task_id, "title": body.title})

    async def _open(engine: ChatEngine, body: _NewThread, about: Row | None = None) -> Row:
        if not engine.offers(body.agent):
            raise HTTPException(422, "Este agente no está disponible.")
        if not engine.reads(body.repo) or (about and body.repo == GENERAL):
            raise HTTPException(422, "Este repositorio no está disponible.")
        if engine.store.by_client_id(body.client_id) is None:
            await check(engine, body.agent, {}, body.options)
            if not engine.offers(body.agent):  # Its account may be gone by now.
                raise HTTPException(422, "Este agente no está disponible.")
        if body.works and (body.repo == GENERAL or not engine.can_work(body.agent)):
            raise _only_reads()
        text = _clean(body)
        if body.schedule and (body.works or not text):
            raise _cannot_repeat() if body.works else _nothing_to_do()
        given = (text, about, _state(body), body.images, body.charge, body.options, body.works)
        given += (body.schedule.model_dump() | {"paused": False} if body.schedule else None,)
        try:
            made = _public(engine.open_thread(body.agent, body.repo, body.client_id, *given))
            first = engine.store.by_client_id(body.client_id)
            return made | {"charge": first["data"].get("charge") if first else None}
        except Unpaid as exc:
            raise _unpaid() from exc
        except NoCapacity as exc:
            raise _full() from exc
        except KeyError as exc:
            raise _lost_image() from exc

    @app.get("/api/threads/{thread_id}")
    async def read_thread(
        thread: _Thread,
        engine: _Engine,
        before: Annotated[int | None, Query(ge=0, le=MAX_NUMBER)] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 60,
    ) -> Row:
        items = engine.store.page(thread["id"], before=before, limit=limit)
        more = bool(items) and items[0]["pos"] > 1
        return {"thread": _public(thread), "items": items, "more": more, "rev": engine.store.rev}

    @app.patch("/api/threads/{thread_id}")
    async def change(body: _Name | _Chosen | _Allowed, thread: _Thread, engine: _Engine) -> Row:
        if isinstance(body, _Chosen):
            options = None
            while options is None:
                before = thread["options"]
                options = await check(engine, thread["agent"], before, body.options)
                now = engine.store.thread(thread["id"])
                if now is None:
                    raise _gone()
                if now["options"] != before:  # Another screen has chosen something meanwhile.
                    thread, options = now, None
            return _public(engine.choose(thread["id"], options))
        if isinstance(body, _Allowed):
            try:
                return _public(await engine.let_work(thread["id"]))
            except CannotWork as exc:
                raise _only_reads() from exc
            except CannotRepeat as exc:
                raise _cannot_repeat() from exc
            except Busy as exc:
                raise _answering() from exc
            except KeyError as exc:
                raise _gone() from exc
        title = "".join(c for c in " ".join(body.title.split()) if c >= " ")
        if not any(c.isprintable() and c != " " for c in title):
            raise HTTPException(422, "Escribe un nombre.")
        return _public(engine.rename(thread["id"], title))

    @app.post("/api/threads/{thread_id}/schedule")
    async def repeat(body: _Schedule, thread: _Thread, engine: _Engine) -> Row:
        rule = body.model_dump() | {"text": body.text.strip()}
        if not rule["text"]:
            raise _nothing_to_do()
        try:
            return _public(engine.repeat(thread["id"], rule))
        except CannotRepeat as exc:
            raise _cannot_repeat() from exc

    @app.delete("/api/threads/{thread_id}/schedule")
    async def repeat_no_more(thread: _Thread, engine: _Engine) -> Row:
        return _public(engine.repeat(thread["id"], None))

    @app.get("/api/schedules/due")
    async def due(engine: _Engine) -> list[Row]:
        """For kband, that has what each message carries."""
        return [
            {
                "thread_id": thread["id"],
                "agent": thread["agent"],
                "repo": thread["repo"],
                "task_id": (thread["about"] or {}).get("task_id"),
                "zone": thread["schedule"]["zone"],
                "due": thread["schedule"]["next_at"],
            }
            for thread in engine.due()
        ]

    @app.post("/api/threads/{thread_id}/run", status_code=202)
    async def run(body: _Run, thread: _Thread, engine: _Engine) -> Row:
        state = body.state.model_dump() if body.state else None
        try:
            if not engine.available(thread):
                raise HTTPException(409, "El agente o el repositorio de este hilo ya no está.")
            return _with_charge(engine.run(thread["id"], body.due, state, body.charge))
        except NotDue as exc:
            raise _not_due() from exc
        except CannotRepeat as exc:
            raise HTTPException(409, "Este hilo puede cambiar código y no se repite.") from exc
        except (Busy, NoCapacity) as exc:
            raise HTTPException(423, "Ahora no puede ser: hay otra respuesta en marcha.") from exc
        except Unpaid as exc:
            raise _unpaid() from exc

    @app.post("/api/threads/{thread_id}/now", status_code=202)
    async def do_now(body: _Now, thread: _Thread, engine: _Engine) -> Row:
        state = body.state.model_dump() if body.state else None
        try:
            if not engine.available(thread):
                raise HTTPException(409, "El agente o el repositorio de este hilo ya no está.")
            return _with_charge(engine.do_now(thread["id"], body.client_id, state, body.charge))
        except CannotRepeat as exc:
            raise HTTPException(409, "Este hilo ya no se repite.") from exc
        except Busy as exc:
            raise _answering() from exc
        except NoCapacity as exc:
            raise _full() from exc
        except Unpaid as exc:
            raise _unpaid() from exc

    @app.post("/api/threads/{thread_id}/missed", status_code=204)
    async def missed(body: _Missed, thread: _Thread, engine: _Engine) -> None:
        try:
            engine.missed(thread["id"], body.due, body.reason)
        except NotDue as exc:
            raise _not_due() from exc

    @app.get("/api/threads/{thread_id}/changes")
    async def changes(thread: _Thread, engine: _Engine) -> Row:
        """What the agent has changed, to be looked at. ``mark`` tells it from anything else."""
        patch = await _changes(engine, thread)
        text = patch.decode(errors="replace")
        return {"patch": text, "mark": hashlib.sha256(patch).hexdigest() if patch else ""}

    @app.get("/api/threads/{thread_id}/patch")
    async def patch(thread: _Thread, engine: _Engine) -> Row:
        """The same for kband, exactly as it is."""
        found = await _changes(engine, thread)
        return {"patch": base64.b64encode(found).decode(), "title": thread["title"]} | {
            "copy_id": thread["work"]["copy"],
            "base": thread["work"]["base"],
        }

    async def _changes(engine: ChatEngine, thread: Row) -> bytes:
        if thread["work"] is None:
            raise HTTPException(409, "En este hilo el agente solo lee.")
        try:
            return await engine.changes(thread["id"])
        except Busy as exc:
            raise _answering() from exc
        except WorkError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/threads/{thread_id}/delivered", status_code=204)
    async def delivered(body: _Delivered, thread: _Thread, engine: _Engine) -> None:
        engine.delivered(thread["id"], body.copy_id, body.url)

    @app.delete("/api/threads/{thread_id}/work")
    async def discard(thread: _Thread, engine: _Engine) -> Row:
        try:
            return _public(await engine.discard(thread["id"]))
        except Busy as exc:
            raise _answering() from exc
        except KeyError as exc:
            raise _gone() from exc

    @app.delete("/api/threads/{thread_id}", status_code=204)
    async def delete(thread: _Thread, engine: _Engine) -> None:
        try:
            await engine.delete(thread["id"])
        except Busy as exc:
            raise HTTPException(409, "Este hilo está respondiendo. Detenlo para borrarlo.") from exc

    @app.post("/api/threads/{thread_id}/messages", status_code=202)
    async def send(body: _Message, thread: _Thread, engine: _Engine) -> Row:
        given = (_clean(body), _state(body), body.images, body.charge)
        item = _ask(engine, thread, lambda: engine.send(thread["id"], body.client_id, *given))
        return _with_charge(item)

    @app.post("/api/threads/{thread_id}/drafts", status_code=202)
    async def draft(body: _Draft, thread: _Thread, engine: _Engine) -> Row:
        if thread["repo"] == GENERAL:
            raise HTTPException(422, "Este hilo no trata de ningún proyecto.")
        given = body.model_dump(exclude={"client_id", "mode"}) if body.mode == "update" else {}
        given["charge"] = body.charge
        try:
            item = _ask(
                engine,
                thread,
                lambda: engine.draft(thread["id"], body.client_id, body.mode, **given),
            )
            return _with_charge(item)
        except ValueError as exc:
            raise HTTPException(422, "Este hilo no trata de ninguna ficha.") from exc

    @app.get("/api/threads/{thread_id}/drafts/{draft_id}")
    async def read_draft(proposal: _Proposal, thread: _Thread) -> Row:
        return {"thread": _public(thread), "draft": proposal}

    @app.post("/api/threads/{thread_id}/drafts/{draft_id}/saved")
    async def saved(body: _Saved, proposal: _Proposal, engine: _Engine) -> Row:
        return engine.saved(proposal["thread_id"], proposal["id"], body.item_id, body.title)

    def _ask(engine: ChatEngine, thread: Row, start: Callable[[], Row]) -> Row:
        if not engine.available(thread):
            raise HTTPException(409, "El agente o el repositorio de este hilo ya no está.")
        try:
            return start()
        except Busy as exc:
            raise HTTPException(409, "Este hilo todavía está respondiendo.") from exc
        except NoCapacity as exc:
            raise _full() from exc
        except Unpaid as exc:
            raise _unpaid() from exc
        except KeyError as exc:
            raise _lost_image() from exc

    @app.post("/api/threads/{thread_id}/seen", status_code=204)
    async def seen(thread: _Thread, engine: _Engine) -> None:
        engine.seen(thread["id"])

    @app.post("/api/threads/{thread_id}/cancel")
    async def cancel(thread: _Thread, engine: _Engine) -> Row:
        return {"cancelled": engine.cancel(thread["id"])}

    @app.get("/api/threads/{thread_id}/events")
    async def events(
        thread: _Thread, engine: _Engine, request: Request, since: _Revision = 0
    ) -> StreamingResponse:
        last = request.headers.get("last-event-id", "")
        cursor = max(since, min(int(last), MAX_NUMBER)) if _is_revision(last) else since
        return StreamingResponse(
            stream(engine, thread["id"], cursor),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
        )

    return app


def _public(thread: Row) -> Row:
    shown = {key: value for key, value in thread.items() if key not in ("session_id", "work")}
    work = thread["work"]
    return shown | {"work": {"copy": bool(work["copy"]), "pr": work["pr"]} if work else None}


def _only_reads() -> HTTPException:
    return HTTPException(422, "Este agente no puede cambiar código.")


def _cannot_repeat() -> HTTPException:
    return HTTPException(422, "Un hilo que se repite no puede cambiar código.")


def _nothing_to_do() -> HTTPException:
    return HTTPException(422, "Escribe qué hay que hacer cada vez.")


def _not_due() -> HTTPException:
    return HTTPException(404, "Esta vez ya se hizo o ha cambiado.")


def _gone() -> HTTPException:
    return HTTPException(404, "Este hilo ya no existe.")


def _answering() -> HTTPException:
    return HTTPException(409, "El agente está trabajando. Espera a que termine o detenlo.")


def _state(body: _Message) -> Row | None:
    return body.state.model_dump() if body.state else None


def _image_type(start: bytes) -> str | None:
    """What it is, whatever it says it is."""
    if start.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if start.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return "image/webp" if start[:4] == b"RIFF" and start[8:12] == b"WEBP" else None


def _with_charge(item: Row) -> Row:
    return item | {"charge": item["data"].get("charge")}


def _unpaid() -> HTTPException:
    return HTTPException(402, "Este agente gasta tu cuota y kband no ha reservado la llamada.")


def _lost_image() -> HTTPException:
    return HTTPException(
        422, "Una de las imágenes ya no se puede usar aquí. Quítala y adjúntala otra vez."
    )


def _clean(body: _Message) -> str:
    text = body.text.strip()
    if not text and not body.images:
        raise HTTPException(422, "Escribe un mensaje.")
    return text


def _is_revision(text: str) -> bool:
    return text.isascii() and text.isdecimal() and len(text) < 20


def _full() -> HTTPException:
    return HTTPException(429, "Otro chat está respondiendo. Espera a que termine.")


def _frame(event: str, rev: int, data: Any) -> str:
    return f"id: {rev}\nevent: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def stream(engine: ChatEngine, thread_id: str, since: int) -> AsyncIterator[str]:
    # Subscribing and reading the backlog happen without an await in between, so no change can
    # fall in the gap; anything queued with an older revision is already in the backlog.
    queue = engine.hub.subscribe(thread_id)
    try:
        rev = engine.store.rev
        if since > rev:
            since = 0  # From a database that was replaced by an older copy: start again.
        backlog = engine.store.changed_since(thread_id, since)
        thread = engine.store.thread(thread_id)
        if thread is None:
            return  # Deleted just now: the page asks and is told.
        # Ids stay at `since` until the whole backlog is out: a cut halfway replays it all.
        yield "".join(_frame("item", since, item) for item in backlog) + _frame(
            "thread", rev, _public(thread)
        )
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), KEEPALIVE)
            except TimeoutError:
                # A real event, not a comment: the page uses it to notice a dead connection.
                yield "event: ping\ndata: {}\n\n"
                continue
            if event is None:
                return
            if event["rev"] > rev:
                data = _public(event["data"]) if event["event"] == "thread" else event["data"]
                yield _frame(event["event"], event["rev"], data)
    finally:
        engine.hub.unsubscribe(thread_id, queue)
