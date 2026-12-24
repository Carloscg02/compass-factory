"""Tells the devices of the person that an answer is ready (Web Push, RFC 8030 and 8292).

The message travels empty and the device asks kband what to show: nothing of a conversation goes
through Apple, Google or Mozilla, and there is nothing to encrypt. What has to be signed is signed
by the ``openssl`` of the system.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from compass_factory.ports.chat import ChatStorePort, Row

log = logging.getLogger(__name__)

# The address comes from a browser: without a list this server could be sent anywhere.
SERVICES = (
    "fcm.googleapis.com",
    ".push.apple.com",
    ".push.services.mozilla.com",
    ".notify.windows.com",
)
_SIGNED_FOR = 12 * 3600  # Services refuse more than a day; Apple, renewing within the hour.
_KEEP = 3600  # How long a service holds a message for a device that is off.
_GONE = (404, 410)


def known_service(endpoint: str) -> bool:
    try:
        parts = urlsplit(endpoint)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return False
    known = any(host == name or (name[0] == "." and host.endswith(name)) for name in SERVICES)
    return parts.scheme == "https" and known and port in (None, 443) and not parts.username


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _openssl(*args: str, given: bytes = b"") -> bytes:
    return subprocess.run(
        ["openssl", *args], input=given, capture_output=True, check=True, timeout=10
    ).stdout


def _raw_signature(der: bytes) -> bytes:
    """openssl wraps the two numbers in DER; the token wants them bare, 32 bytes each."""
    numbers, at = b"", 2
    for _ in range(2):
        size = der[at + 1]
        number = der[at + 2 : at + 2 + size]
        numbers += number.lstrip(b"\0").rjust(32, b"\0")
        at += 2 + size
    return numbers


class WebPush:
    def __init__(self, key: Path, store: ChatStorePort) -> None:
        """Raises OSError or SubprocessError when this system cannot sign."""
        self._key, self._store = key, store
        if not key.is_file():
            made = _openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout")
            key.touch(mode=0o600)
            key.write_bytes(made)
        # The key itself is the last 65 bytes of its envelope.
        public = _openssl("ec", "-in", str(key), "-pubout", "-outform", "DER")[-65:]
        self.public_key = _b64(public)
        self._signed: dict[tuple[str, str], tuple[float, str]] = {}
        # What each device has yet to show, by thread, and the last thing it was given.
        self._waiting: dict[str, dict[str, Row]] = {}
        self._shown: dict[str, Row] = {}

    async def enable(self, endpoint: str, contact: str, test: bool) -> bool:
        """Remember a device. With ``test`` it is sent a notice, and False means it was refused."""
        self._store.add_device(endpoint, contact)
        if not test:
            return True
        hello = "Te avisaré aquí cuando termine una respuesta."
        notice = {"title": "Avisos activados", "body": hello, "thread_id": None}
        if await self._send(endpoint, contact, "prueba", notice):
            return True
        self.disable(endpoint)
        return False

    def disable(self, endpoint: str) -> None:
        self._store.drop_device(endpoint)
        self._waiting.pop(endpoint, None)
        self._shown.pop(endpoint, None)

    async def answered(self, thread: Row, ok: bool) -> None:
        body = "El agente ha respondido." if ok else "El agente no pudo terminar la respuesta."
        notice = {"title": thread["title"], "body": body, "thread_id": thread["id"]}
        devices = self._store.devices()
        await asyncio.gather(*(self._send(*device, thread["id"], notice) for device in devices))

    def take(self, endpoint: str) -> list[Row]:
        """What a device that was woken up has to show.

        One waking may take what several announced. The next ones get the last notice again,
        because a phone that shows nothing loses its permission.
        """
        found = list(self._waiting.pop(endpoint, {}).values())
        if found:
            self._shown[endpoint] = found[-1]
            return [{**notice, "again": False} for notice in found]
        return [{**self._shown[endpoint], "again": True}] if endpoint in self._shown else []

    async def _send(self, endpoint: str, contact: str, topic: str, notice: Row) -> bool:
        """Best effort: whatever happens here, the answer is already saved."""
        waiting = self._waiting.setdefault(endpoint, {})
        waiting.pop(topic, None)  # So that the newest is the last one.
        waiting[topic] = notice
        try:
            token = await self._token(endpoint, contact)
            headers = {
                "Authorization": f"vapid t={token}, k={self.public_key}",
                "TTL": str(_KEEP),
                "Urgency": "high",
                "Topic": topic,  # A newer one of the same thread takes its place.
            }
            async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                answer = await client.post(endpoint, headers=headers)
        except (OSError, subprocess.SubprocessError, httpx.HTTPError):
            log.exception("a notice could not be sent")
            return False
        if answer.status_code in _GONE:
            self.disable(endpoint)
        elif not answer.is_success:
            host = urlsplit(endpoint).hostname
            log.warning("%s refused a notice: %s %s", host, answer.status_code, answer.text[:200])
        return answer.is_success

    async def _token(self, endpoint: str, contact: str) -> str:
        parts = urlsplit(endpoint)
        audience = f"{parts.scheme}://{parts.netloc}"
        until, token = self._signed.get((audience, contact), (0.0, ""))
        if until - time.time() < _SIGNED_FOR / 2:
            until = time.time() + _SIGNED_FOR
            claims = {"aud": audience, "exp": int(until), "sub": contact}
            text = ".".join(
                _b64(json.dumps(part).encode()) for part in ({"typ": "JWT", "alg": "ES256"}, claims)
            )
            sign = ("dgst", "-sha256", "-sign", str(self._key))
            der = await asyncio.to_thread(_openssl, *sign, given=text.encode())
            token = f"{text}.{_b64(_raw_signature(der))}"
            self._signed[audience, contact] = until, token
        return token
