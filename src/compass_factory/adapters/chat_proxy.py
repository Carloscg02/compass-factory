"""kband as the only door to the chat service: session checked here, then relayed on loopback.

The service lives apart so that a kband release does not cut answers in progress. Its token is
added here and never leaves the server.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import anyio
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

_MIN_TOKEN = 32
_MAX_BODY = 256 * 1024
_MAX_IMAGE = 1_600_000  # The service has the exact limit.
_IMAGES = ("image/jpeg", "image/png", "image/webp")
_ROUTES = {
    "GET": re.compile(
        r"meta|accounts|agents/[a-z]{1,20}/choices|images/[0-9a-f]{32}|threads|threads/[0-9a-f]{32}(/events|/changes)?|cards/[A-Za-z0-9_-]{1,64}/threads"
    ),
    # New threads and messages go through ``chat_state``.
    "POST": re.compile(
        r"images|search|devices|notices|threads/[0-9a-f]{32}/(cancel|seen|schedule)"
        r"|accounts/[a-z]{1,20}/(login|code|stop)"
    ),
    "PATCH": re.compile(r"threads/[0-9a-f]{32}"),
    "DELETE": re.compile(r"threads/[0-9a-f]{32}(/work|/schedule)?|accounts/[a-z]{1,20}"),
}
# The service pings its streams every 15 s: longer silence means it is gone.
_TIMEOUT = httpx.Timeout(10, read=45)
_FIXED_HEADERS = {"cache-control": "no-store", "x-content-type-options": "nosniff"}
_RELAYED_HEADERS = ("content-type", "cache-control", "x-accel-buffering")


@dataclass(frozen=True, slots=True)
class ChatLink:
    url: str
    token: str = field(repr=False)


def link_from_env(environ: Mapping[str, str]) -> ChatLink | None:
    """Where the chat service is, or None when this server has no chat."""
    url = environ.get("COMPASS_CHAT_URL", "").strip().rstrip("/")
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError("COMPASS_CHAT_URL must be an http address on this machine")
    token = environ.get("COMPASS_CHAT_TOKEN", "").strip()
    if len(token) < _MIN_TOKEN:
        raise ValueError(f"COMPASS_CHAT_TOKEN needs at least {_MIN_TOKEN} characters")
    return ChatLink(url, token)


def build_chat_router(link: ChatLink | None, authenticate: Callable[..., Any]) -> APIRouter:
    router = APIRouter(prefix="/api/chat", dependencies=[Depends(authenticate)])

    @router.get("/status")
    async def status() -> dict[str, bool]:
        return {"enabled": link is not None}

    @router.api_route("/{path:path}", methods=list(_ROUTES))
    async def relay(path: str, request: Request) -> Response:
        if link is None or not _ROUTES[request.method].fullmatch(path):
            raise HTTPException(404, "No existe.")
        headers = {"Authorization": f"Bearer {link.token}"}
        body = b""
        if request.method in ("POST", "PATCH"):
            # Other content types can be sent from a foreign page without asking permission.
            kind = request.headers.get("content-type", "").split(";")[0]
            image = path == "images"
            if kind not in (_IMAGES if image else ("application/json",)):
                expected = "una imagen JPEG, PNG o WebP" if image else "JSON"
                raise HTTPException(415, f"Se esperaba {expected}.")
            body = await _read_body(request, _MAX_IMAGE if image else _MAX_BODY)
            headers["Content-Type"] = kind
        elif "last-event-id" in request.headers:
            headers["Last-Event-ID"] = request.headers["last-event-id"]

        # One client per request, without proxies from the environment nor TLS to set up.
        client = httpx.AsyncClient(timeout=_TIMEOUT, trust_env=False, verify=False)
        outgoing = client.build_request(
            request.method,
            f"{link.url}/api/{path}",
            params=request.query_params,
            headers=headers,
            content=body,
        )
        try:
            answer = await client.send(outgoing, stream=True)
        except httpx.HTTPError as exc:
            await client.aclose()
            raise _unavailable() from exc
        kept = {name: answer.headers[name] for name in _RELAYED_HEADERS if name in answer.headers}
        if kept.get("content-type", "").startswith("text/event-stream"):
            return StreamingResponse(_events(client, answer), answer.status_code, kept)
        try:
            content = await answer.aread()
        except httpx.HTTPError as exc:
            raise _unavailable() from exc
        finally:
            await client.aclose()
        if answer.status_code in (401, 403) or answer.status_code >= 500:
            # Our own token was refused, or the service broke: not the person's session.
            raise _unavailable()
        return Response(content, answer.status_code, {**kept, **_FIXED_HEADERS})

    return router


def ask_service(link: ChatLink, method: str, path: str, body: Any = None) -> Any:
    """One question to the service from kband itself. Its refusals keep status and explanation."""
    try:
        with httpx.Client(timeout=_TIMEOUT, trust_env=False, verify=False) as client:
            headers = {"Authorization": f"Bearer {link.token}"}
            answer = client.request(method, f"{link.url}/api/{path}", headers=headers, json=body)
    except httpx.HTTPError as exc:
        raise _unavailable() from exc
    if answer.status_code in (401, 403) or answer.status_code >= 500:
        raise _unavailable()
    if answer.is_error:
        raise HTTPException(answer.status_code, answer.json().get("detail"))
    return answer.json() if answer.content else None


def _unavailable() -> HTTPException:
    return HTTPException(503, "El chat no está disponible ahora mismo. El resto de kband funciona.")


async def _read_body(request: Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise HTTPException(413, "Es demasiado grande.")
    return bytes(body)


async def _events(client: httpx.AsyncClient, answer: httpx.Response) -> AsyncIterator[bytes]:
    try:
        async for chunk in answer.aiter_raw():
            yield chunk
    except httpx.HTTPError:
        return  # The service stopped: the page reconnects and catches up by revision.
    finally:
        with anyio.CancelScope(shield=True):
            await answer.aclose()
            await client.aclose()
