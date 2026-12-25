"""Where the chat and the backlog meet: threads about an item, and proposals saved into it.

The chat service knows nothing about the backlog. kband hands it the text of an item, and writes
to the backlog what the person has reviewed. The agent never gets to write.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from compass_factory.adapters.chat_proxy import ChatLink, ask_service
from compass_factory.adapters.chat_state import Asked, ClientId, StateSource, ThreadId
from compass_factory.core.backlog import BacklogService
from compass_factory.core.backlog_link import compose_item_context_brief, content_rev
from compass_factory.core.chat_draft import MAX_TITLE, can_rewrite
from compass_factory.core.models import BacklogItemRecord, BacklogPriority
from compass_factory.ports.backlog_store import BacklogItemChangedError, BacklogItemNotFoundError

log = logging.getLogger(__name__)

# An item longer than this would come back shortened by the agent.
_MAX_REWRITE = 40_000
_MAX_BRIEF = 60_000

_ItemId = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class _Discuss(Asked):
    agent: str


class _Ask(BaseModel):
    client_id: ClientId
    mode: Literal["create", "update"]


class _Reviewed(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    summary: str = Field(max_length=100_000)
    details_md: str = Field(max_length=100_000)
    priority: BacklogPriority
    # Only for a new item: the phase it goes in.
    parent_id: str | None = None
    # Only for an update: the text the person has compared the proposal with.
    base_rev: str | None = None


def build_cards_router(
    link: ChatLink | None,
    authenticate: Callable[..., Any],
    backlog: BacklogService,
    resolve_repo: Callable[[str], Path],
    live_context: Callable[[BacklogItemRecord], str],
    serialize: Callable[[BacklogItemRecord], dict[str, Any]],
    state: StateSource,
) -> APIRouter:
    router = APIRouter(prefix="/api/chat", dependencies=[Depends(authenticate)])
    creating = threading.Lock()

    def service(method: str, path: str, body: Any = None) -> Any:
        if link is None:
            raise HTTPException(404, "No existe.")
        return ask_service(link, method, path, body)

    def item_of(item_id: str) -> BacklogItemRecord:
        try:
            return backlog.get_item(item_id)
        except BacklogItemNotFoundError as exc:
            raise HTTPException(404, "La ficha ya no existe.") from exc

    def context_of(item: BacklogItemRecord) -> str:
        parent = None
        if item.parent_id:
            try:
                parent = backlog.get_item(item.parent_id)
            except BacklogItemNotFoundError:
                pass
        brief = compose_item_context_brief(item, parent)
        if len(brief) > _MAX_BRIEF:
            brief = f"{brief[:_MAX_BRIEF]}\n[…recortado]"
        try:
            return f"{brief}\n\n{live_context(item)}"
        except Exception:
            log.exception("the state of the repository could not be read")
            return brief

    @router.post("/cards/{item_id}/threads", status_code=201)
    def discuss(item_id: _ItemId, body: _Discuss) -> Any:
        item = item_of(item_id)
        about = {"title": item.title[:MAX_TITLE], "context": context_of(item)}
        given = {
            **body.message(),
            "repo": item.repo_alias,
            **about,
            "state": state.read(body.time_zone),
        }
        return state.budget.pay(
            service,
            body.agent,
            lambda paid: service("POST", f"cards/{item_id}/threads", given | paid),
        )

    @router.post("/threads/{thread_id}/drafts", status_code=202)
    def ask(thread_id: ThreadId, body: _Ask) -> Any:
        extra: dict[str, Any] = {}
        thread = service("GET", f"threads/{thread_id}?limit=1")["thread"]
        if body.mode == "update":
            about = thread["about"]
            if about is None or "item_id" not in about:
                raise HTTPException(422, "Este hilo no trata de ninguna ficha.")
            item = item_of(about["item_id"])
            if len(item.summary) + len(item.details_md) > _MAX_REWRITE:
                raise HTTPException(
                    422, "La ficha es demasiado larga para reescribirla desde el chat."
                )
            card = {
                "title": item.title,
                "summary": item.summary,
                "priority": item.priority.value,
                "details_md": item.details_md,
            }
            if not can_rewrite(card):
                raise HTTPException(
                    422, "El agente no podría devolver esta ficha entera. Edítala desde el backlog."
                )
            extra = {
                "card": card,
                "base_rev": content_rev(item),
                "context": context_of(item),
            }
        given = {**body.model_dump(), **extra}
        return state.budget.pay(
            service,
            thread["agent"],
            lambda paid: service("POST", f"threads/{thread_id}/drafts", given | paid),
        )

    @router.post("/threads/{thread_id}/drafts/{draft_id}/save")
    def save(thread_id: ThreadId, draft_id: ThreadId, body: _Reviewed) -> Any:
        read = service("GET", f"threads/{thread_id}/drafts/{draft_id}")
        proposal = read["draft"]["data"]
        # The same proposal always gives the same id: the primary key makes a second one impossible.
        new_id = f"bl-{hashlib.sha256(draft_id.encode()).hexdigest()[:10]}"
        item_id = proposal.get("item_id", new_id)
        # A text to compare with means that the new item was saved before, and is now corrected.
        creates = proposal["mode"] == "create" and body.base_rev is None
        try:
            if creates:
                item = create(new_id, read["thread"]["repo"], body, proposal.get("saved"))
            else:
                item = backlog.revise_item(
                    item_id,
                    body.base_rev or proposal.get("base_rev", ""),
                    title=body.title,
                    summary=body.summary,
                    details_md=body.details_md,
                    priority=body.priority,
                )
        except BacklogItemNotFoundError as exc:
            raise HTTPException(404, "La ficha ya no existe.") from exc
        except BacklogItemChangedError:
            detail = (
                "La ficha cambió mientras la revisabas. No se ha guardado nada: mira qué cambiaría"
                " ahora."
            )
            return JSONResponse({"detail": detail, "item": serialize(item_of(item_id))}, 409)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        noted = True
        try:
            saved = {"item_id": item.item_id, "title": item.title[:MAX_TITLE]}
            service("POST", f"threads/{thread_id}/drafts/{draft_id}/saved", saved)
        except HTTPException:
            # The item is safe. Saving again changes nothing in it and completes the note.
            noted = False
        written = (body.title, body.summary.strip(), body.details_md, body.priority)
        same_text = (item.title, item.summary, item.details_md, item.priority) == written
        same_phase = item.parent_id == (body.parent_id or None)
        if creates and not (same_text and same_phase):
            # It had been saved before, with something else: say it instead of dropping this.
            detail = f"Esta propuesta ya se guardó como «{item.title}»."
            if not same_phase:
                detail += " Su fase se cambia desde la propia ficha."
            return JSONResponse({"detail": detail, "item": serialize(item)}, 409)
        return {"item": serialize(item), "noted": noted}

    def create(
        item_id: str, repo: str, body: _Reviewed, saved: dict[str, str] | None
    ) -> BacklogItemRecord:
        with creating:
            try:
                return backlog.get_item(item_id)
            except BacklogItemNotFoundError as exc:
                if saved:
                    raise HTTPException(410, "La ficha ya se guardó y después se borró.") from exc
            try:
                repo_path = resolve_repo(repo)
            except HTTPException as exc:
                raise HTTPException(
                    422, f"kband no tiene configurado el repositorio «{repo}»."
                ) from exc
            if body.parent_id:
                try:
                    backlog.get_item(body.parent_id)
                except BacklogItemNotFoundError as exc:
                    raise HTTPException(422, "La fase elegida ya no existe.") from exc
            return backlog.create_item(
                item_id=item_id,
                repo_alias=repo,
                repo_path=repo_path,
                title=body.title,
                parent_id=body.parent_id,
                summary=body.summary,
                details_md=body.details_md,
                priority=body.priority,
            )

    return router
