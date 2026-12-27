"""Where a person manages their bots and decides about what they propose."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from compass_factory.adapters.mcp_door import MCP_PATH
from compass_factory.core.bots import Bot, BotDesk, BotLevel, Grant, ProposalStatus
from compass_factory.core.models import BacklogItemRecord

_Id = Annotated[str, PathParam(pattern=r"^[0-9a-f]{12}$")]


class _GrantBody(BaseModel):
    repo_alias: str = Field(min_length=1, max_length=200)
    level: BotLevel
    daily_proposals: int = Field(5, ge=1, le=50)
    daily_launches: int = Field(2, ge=1, le=20)

    def grant(self) -> Grant:
        return Grant(self.repo_alias, self.level, self.daily_proposals, self.daily_launches)


class _NewBot(BaseModel):
    name: str = Field(max_length=200)
    grants: list[_GrantBody] = Field(max_length=100)


class _BotChanges(BaseModel):
    name: str | None = Field(None, max_length=200)
    grants: list[_GrantBody] | None = Field(None, max_length=100)


def build_bots_router(
    desk: BotDesk,
    authenticate: Callable[..., Any],
    *,
    serialize_item: Callable[[BacklogItemRecord], dict[str, Any]],
    http_error: Callable[[Exception], HTTPException],
) -> APIRouter:
    router = APIRouter(prefix="/api", dependencies=[Depends(authenticate)])

    def attempt[T](action: Callable[[], T]) -> T:
        try:
            return action()
        except Exception as exc:
            raise http_error(exc) from exc

    def shown(bot: Bot) -> dict[str, Any]:
        return {
            "bot_id": bot.bot_id,
            "name": bot.name,
            "created_at": bot.created_at,
            "last_used_at": bot.last_used_at,
            "grants": [
                {
                    "repo_alias": g.repo_alias,
                    "level": g.level.value,
                    "daily_proposals": g.daily_proposals,
                    "daily_launches": g.daily_launches,
                }
                for g in bot.grants
            ],
            "recent_calls": [
                {"at": c.at, "tool": c.tool, "repo_alias": c.repo_alias, "outcome": c.outcome}
                for c in desk.store.recent_calls(bot.bot_id)
            ],
        }

    @router.get("/bots")
    def list_bots() -> dict[str, Any]:
        return {"bots": [shown(bot) for bot in desk.store.list_bots()], "mcp_path": MCP_PATH}

    @router.post("/bots", status_code=201)
    def create_bot(body: _NewBot) -> dict[str, Any]:
        bot, key = attempt(lambda: desk.create(body.name, [g.grant() for g in body.grants]))
        return {"bot": shown(bot), "key": key, "mcp_path": MCP_PATH}

    @router.patch("/bots/{bot_id}")
    def update_bot(bot_id: _Id, body: _BotChanges) -> dict[str, Any]:
        grants = None if body.grants is None else [g.grant() for g in body.grants]
        return {"bot": shown(attempt(lambda: desk.update(bot_id, body.name, grants)))}

    @router.delete("/bots/{bot_id}")
    def revoke_bot(bot_id: _Id) -> dict[str, bool]:
        if not desk.store.revoke_bot(bot_id):
            raise HTTPException(404, "Ese bot ya no existe.")
        return {"revoked": True}

    @router.get("/bot-proposals")
    def proposals() -> dict[str, Any]:
        return {
            "proposals": [
                {
                    "proposal_id": p.proposal_id,
                    "bot_name": p.bot_name,
                    "repo_alias": p.repo_alias,
                    "title": p.title,
                    "reason": p.reason,
                    "details": p.details,
                    "created_at": p.created_at,
                }
                for p in desk.store.list_proposals(ProposalStatus.PENDING)
            ]
        }

    @router.post("/bot-proposals/{proposal_id}/accept")
    def accept(proposal_id: _Id) -> dict[str, Any]:
        return {"item": serialize_item(attempt(lambda: desk.accept(proposal_id)))}

    @router.post("/bot-proposals/{proposal_id}/discard")
    def discard(proposal_id: _Id) -> dict[str, bool]:
        attempt(lambda: desk.discard(proposal_id))
        return {"discarded": True}

    return router
