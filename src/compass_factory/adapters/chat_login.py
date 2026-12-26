"""Connecting an account from the browser, with the program of the provider itself.

It asks the person to open a page of the provider, and some of them to bring a code back. kband
passes both on. The account goes from the program to its home: nobody here sees it, and what the
program writes is neither kept nor shown, except the address and the code to type there.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import signal
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from compass_factory.adapters import chat_home
from compass_factory.adapters.chat_agents import finish
from compass_factory.adapters.chat_installed import Installed
from compass_factory.ports.chat import Row

log = logging.getLogger(__name__)

LOGIN_TIMEOUT = 15 * 60.0  # What the codes of the providers last.
_LOGOUT_TIMEOUT = 30.0
_MAX_OUTPUT = 64 * 1024
# Colours, and links of terminal.
_ANSI = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_USER_CODE = re.compile(r"(?<![\w-])[A-Z0-9]{4}-[A-Z0-9]{4,6}(?![\w-])")


@dataclass(frozen=True, slots=True)
class Account:
    """An installed agent and where it keeps its account."""

    agent: Installed
    folder: Path
    home: Path

    @property
    def connected(self) -> bool:
        return self.agent.ready(self.home)


OnDone = Callable[[], Awaitable[None]]


class _Attempt:
    def __init__(self, account: Account, timeout: float, on_done: OnDone) -> None:
        self._account, self._timeout, self._on_done = account, timeout, on_done
        self.state, self.url, self.code, self.detail = "starting", "", "", ""
        self._process: asyncio.subprocess.Process | None = None
        self._told = False
        self._work = asyncio.create_task(self._run())

    @property
    def shown(self) -> Row:
        asks = self._account.agent.asks
        seen = {"state": self.state, "url": self.url, "code": self.code, "detail": self.detail}
        return seen | {"asks": asks}

    async def _run(self) -> None:
        label = self._account.agent.label
        try:
            async with asyncio.timeout(self._timeout):
                ended = await self._talk()
            done = ended == 0 and self._account.connected
            if done:
                self._account.agent.connected(self._account.home)
                await self._on_done()
        except TimeoutError:
            self.state, self.detail = "failed", "Ha pasado demasiado tiempo. Empieza otra vez."
        except (OSError, RuntimeError):
            log.exception("%s could not be started to connect it", label)
            self.state, self.detail = "failed", f"{label} no arranca en el servidor."
        else:
            if done:
                self.state = "done"
            else:
                log.warning("%s was not connected: it ended with code %s", label, ended)
                self.state, self.detail = "failed", self._why()
        self.url = self.code = ""

    def _why(self) -> str:
        if self._told:
            return "El código no vale o ha caducado. Empieza otra vez para tener uno nuevo."
        if self.url:
            return "No se ha llegado a conectar. Empieza otra vez."
        return f"{self._account.agent.label} no ha dado ningún enlace. Prueba dentro de un rato."

    async def _talk(self) -> int | None:
        account, output = self._account, b""
        with tempfile.TemporaryDirectory() as nothing:
            argv = account.agent.run(
                account.folder, account.home, Path(nothing), *account.agent.login
            )
            self._process = process = await asyncio.create_subprocess_exec(
                *argv,
                env={},
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
            assert process.stdout
            try:
                while chunk := await process.stdout.read(4096):
                    output = (output + chunk)[-_MAX_OUTPUT:]
                    if self.state == "starting":
                        self._look(_ANSI.sub(b"", output).decode(errors="replace"))
                return await process.wait()
            finally:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                await process.wait()

    def _look(self, text: str) -> None:
        agent = self._account.agent
        # Whole: with something behind it.
        link = re.search(rf"(?<!\S){agent.site}[\x21-\x7e]*(?=\s)", text)
        code = _USER_CODE.search(text, link.end()) if link else None
        if link and (agent.asks or code):
            self.url, self.code = link[0], code[0] if code and not agent.asks else ""
            self.state = "waiting"

    def answer(self, code: str) -> bool:
        """Pass on what the person brought. False if nobody is waiting for it."""
        process = self._process
        if self.state != "waiting" or not self._account.agent.asks or not process:
            return False
        assert process.stdin
        process.stdin.write(code.encode() + b"\n")
        self._told, self.state = True, "checking"
        return True

    async def stop(self) -> None:
        self._work.cancel()
        await asyncio.wait({self._work})


class Logins:
    """The accounts of the installed agents, and the attempt to connect one. One at a time."""

    def __init__(self, accounts: dict[str, Account], timeout: float = LOGIN_TIMEOUT) -> None:
        self.accounts, self._timeout = accounts, timeout
        self._name = ""
        self._attempt: _Attempt | None = None
        # Two at once would leave the program of one of them running, and nobody to stop it.
        self._one = asyncio.Lock()

    def shown(self) -> list[Row]:
        return [
            {
                "name": name,
                "label": account.agent.label,
                "connected": account.connected,
                "attempt": self._attempt.shown if self._attempt and name == self._name else None,
            }
            for name, account in self.accounts.items()
        ]

    def connecting(self, name: str) -> bool:
        """Whether the account of that agent may be another one at any moment."""
        attempt = self._attempt
        return bool(attempt and name == self._name and attempt.state not in ("done", "failed"))

    async def start(self, name: str, on_done: OnDone) -> None:
        """In place of any other attempt. ``on_done`` runs once there is a new account."""
        async with self._one:
            await self._stop()
            attempt = _Attempt(self.accounts[name], self._timeout, on_done)
            self._name, self._attempt = name, attempt

    def answer(self, name: str, code: str) -> bool:
        return bool(self._attempt and name == self._name and self._attempt.answer(code))

    async def stop(self, name: str = "") -> None:
        """The attempt of an agent, or the one there is."""
        async with self._one:
            if name in ("", self._name):
                await self._stop()

    async def _stop(self) -> None:
        attempt, self._attempt = self._attempt, None
        if attempt:
            await attempt.stop()

    async def disconnect(self, name: str) -> None:
        """Tell the provider if it can be, and in any case leave no account here."""
        async with self._one:
            if name == self._name:
                await self._stop()
            await self._disconnect(name, self.accounts[name])

    async def _disconnect(self, name: str, account: Account) -> None:
        try:
            with tempfile.TemporaryDirectory() as nothing:
                argv = account.agent.run(
                    account.folder, account.home, Path(nothing), *account.agent.logout
                )
                code, _ = await finish(argv, _LOGOUT_TIMEOUT)
            if code:
                log.warning("%s ended with code %s when it was disconnected", name, code)
        except (OSError, RuntimeError, TimeoutError):
            log.warning("%s could not be told that it is disconnected", name)
        failed = None
        for place in account.agent.accounts:
            try:
                chat_home.remove(account.home, place)
            except OSError as exc:  # The others have to go anyway.
                failed = exc
        if failed:
            raise failed
