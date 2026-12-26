"""Minimal asyncio client for the Agent Client Protocol (JSON-RPC over stdio)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
from pathlib import Path
from typing import Any

from compass_factory.core.chat import Launch
from compass_factory.ports.chat import (
    AgentError,
    AgentExited,
    PermissionHandler,
    Row,
    UpdateHandler,
)

log = logging.getLogger(__name__)

LINE_LIMIT = 16 * 1024 * 1024
START_TIMEOUT = 30.0


class AcpProcess:
    def __init__(
        self,
        launch: Launch,
        log_path: Path,
        on_update: UpdateHandler,
        on_permission: PermissionHandler,
    ) -> None:
        self._launch, self._log_path = launch, log_path
        self._on_update, self._on_permission = on_update, on_permission
        self._proc: asyncio.subprocess.Process | None = None
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next_id = 0
        self._closed = False
        self._tasks: set[asyncio.Task[Any]] = set()
        self.capabilities: Row = {}

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc else None

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def start(self) -> None:
        try:
            with self._log_path.open("wb") as log:
                self._proc = await asyncio.create_subprocess_exec(
                    *self._launch.argv,
                    cwd="/",
                    env=self._launch.env,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=log,
                    limit=LINE_LIMIT,
                    start_new_session=True,
                )
        except OSError as exc:
            raise AgentExited("agent could not be started") from exc
        if self._closed:
            await self.close()
            raise AgentExited("agent was closed while it started")
        self._spawn(self._read_loop(self._proc))
        result = await self.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
                "clientInfo": {"name": "kband", "version": "1"},
            },
            timeout=START_TIMEOUT,
        )
        self.capabilities = result.get("agentCapabilities") or {}

    def _spawn(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _write(self, frame: Row) -> None:
        if not self.alive or self._proc is None or self._proc.stdin is None:
            raise AgentExited("agent is not running")
        try:
            self._proc.stdin.write(json.dumps({"jsonrpc": "2.0", **frame}).encode() + b"\n")
        except (BrokenPipeError, ConnectionResetError, RuntimeError) as exc:
            raise AgentExited("agent closed its input") from exc

    def notify(self, method: str, params: Row) -> None:
        self._write({"method": method, "params": params})

    def call(self, method: str, params: Row) -> asyncio.Future[Any]:
        self._next_id += 1
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[self._next_id] = future
        try:
            self._write({"id": self._next_id, "method": method, "params": params})
        except AgentExited:
            self._pending.pop(self._next_id, None)
            raise
        return future

    async def request(self, method: str, params: Row, *, timeout: float) -> Row:
        try:
            return await asyncio.wait_for(self.call(method, params), timeout) or {}
        except TimeoutError as exc:
            raise AgentError(f"{method}: no answer in {timeout:.0f}s") from exc

    async def _read_loop(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        try:
            while line := await proc.stdout.readline():
                try:
                    frame = json.loads(line)
                except ValueError:
                    continue
                try:
                    self._dispatch(frame)
                except Exception:
                    # One bad message must not end the conversation. Its content is not logged.
                    log.warning("skipped a malformed agent message", exc_info=False)
        except ValueError:
            # A single frame above LINE_LIMIT: the stream can no longer be trusted.
            pass
        finally:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(AgentExited("agent process ended"))
                    # Retrieved here so an abandoned request does not log a warning.
                    future.exception()
            self._pending.clear()
            self._signal(signal.SIGKILL)
            await proc.wait()

    def _dispatch(self, frame: Row) -> None:
        method, params = frame.get("method"), frame.get("params") or {}
        if method and "id" in frame:
            self._spawn(self._answer(frame["id"], method, params))
        elif method == "session/update":
            self._on_update(params.get("sessionId", ""), params.get("update") or {})
        elif method:
            return  # Vendor extensions (some carry account data): ignored, never stored.
        else:
            future = self._pending.pop(frame.get("id"), None)  # type: ignore[arg-type]
            if future is None or future.done():
                return
            if "error" in frame:
                future.set_exception(AgentError(str((frame["error"] or {}).get("message"))))
            else:
                future.set_result(frame.get("result"))

    async def _answer(self, request_id: Any, method: str, params: Row) -> None:
        reply: Row
        if method == "session/request_permission":
            option = await self._on_permission(params)
            outcome = (
                {"outcome": "selected", "optionId": option} if option else {"outcome": "cancelled"}
            )
            reply = {"result": {"outcome": outcome}}
        else:
            reply = {"error": {"code": -32601, "message": "not supported"}}
        with contextlib.suppress(AgentExited):
            self._write({"id": request_id, **reply})

    def _signal(self, sig: int) -> None:
        if self._proc is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self._proc.pid, sig)

    async def close(self) -> None:
        self._closed = True
        if self._proc is None:
            return  # ``start`` will see it, if it was starting.
        if self.alive:
            self._signal(signal.SIGTERM)
            try:
                await asyncio.wait_for(self._proc.wait(), 2)
            except TimeoutError:
                self._signal(signal.SIGKILL)
                await self._proc.wait()
        if self._tasks:
            await asyncio.wait(list(self._tasks), timeout=2)
