"""The program of Claude, unmodified, behind the protocol of the other agents of the chat (ACP).

    python claude_acp.py <folder of its conversations> <its command, in JSON>

It runs outside of the jail and only with the standard library. Each message starts the program
once, inside of the jail, with the conversation it goes on: nothing stays in memory in between.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

_ALWAYS = (
    "-p",
    *("--input-format", "stream-json", "--output-format", "stream-json"),
    *("--verbose", "--include-partial-messages"),
    # Nothing of the repository configures it.
    *("--restricted", "--strict-mcp-config", "--disable-slash-commands"),
    *("--permission-prompts", "none"),
    # The person may have connected another account since the conversation began.
    "--allow-account-switch",
)
# To look at the web. Without being allowed they would ask, and nobody answers.
_WEB = "WebFetch,WebSearch"
# There is no tool to run or to write anything.
READ_ONLY = (*_ALWAYS, "--tools", f"Read,Grep,Glob,{_WEB}", "--allowed-tools", _WEB)
# For a copy of its own.
WORKS = (
    *_ALWAYS,
    "--tools",
    f"Read,Grep,Glob,Edit,Write,Bash,{_WEB}",
    "--allowed-tools",
    f"Bash,Edit,Write,{_WEB}",
)
# Its names for the last of each kind: they go on being valid when a new one comes out.
_DEFAULT = "default"
_OFFERED = {
    "model": {
        _DEFAULT: "Predeterminado",
        "opus": "Opus",
        "fable": "Fable",
        "sonnet": "Sonnet",
        "haiku": "Haiku",
    },
    "effort": {
        _DEFAULT: "Predeterminado",
        "low": "Bajo",
        "medium": "Medio",
        "high": "Alto",
        "xhigh": "Muy alto",
        "max": "Máximo",
    },
}
_KINDS = {
    "Read": "read",
    "Grep": "search",
    "Glob": "search",
    "WebSearch": "search",
    "WebFetch": "fetch",
    "Edit": "edit",
    "Write": "edit",
    "Bash": "execute",
}
_NO_ACCOUNT = re.compile(r"authentication|/login|api key|oauth token|\b401\b", re.I)


class Bridge:
    def __init__(self, talks: Path, command: list[str]) -> None:
        self._talks, self._command = talks, command
        self._chosen: dict[str, dict[str, str]] = {}
        self._running: subprocess.Popen[bytes] | None = None
        self._cancelled = False
        self._lock = threading.Lock()

    # -- the protocol ----------------------------------------------------------------------------

    def serve(self) -> None:
        for line in sys.stdin.buffer:
            frame = json.loads(line)
            method, params = frame.get("method"), frame.get("params") or {}
            if method == "session/cancel":
                self._cancel()
            elif method == "session/prompt":
                # Apart, to hear that it has to stop.
                self._cancelled = False
                threading.Thread(target=self._try, args=(frame["id"], params)).start()
            elif "id" in frame:
                self._answer(frame["id"], str(method), params)
        self._cancel()

    def _answer(self, request: Any, method: str, params: dict[str, Any]) -> None:
        session = params.get("sessionId", "")
        if method == "initialize":
            can = {"promptCapabilities": {"image": True}, "sessionCapabilities": {"resume": {}}}
            return self._say(id=request, result={"protocolVersion": 1, "agentCapabilities": can})
        if method == "session/new":
            session = str(uuid.uuid4())
            return self._say(id=request, result={"sessionId": session, **self._offer(session)})
        if method == "session/resume" and self._talk(session).is_file():
            return self._say(id=request, result=self._offer(session))
        option, value = params.get("configId"), params.get("value")
        if method == "session/set_config_option" and value in _OFFERED.get(str(option), ()):
            self._chosen.setdefault(session, {})[str(option)] = str(value)
            return self._say(id=request, result=self._offer(session))
        return self._fail(request, f"{method} is not possible")

    def _offer(self, session: str) -> dict[str, Any]:
        """What can be chosen, in the way of the protocol."""
        chosen = self._chosen.get(session, {})
        return {
            "configOptions": [
                {
                    "id": option,
                    "category": "model" if option == "model" else "thought_level",
                    "currentValue": chosen.get(option, _DEFAULT),
                    "options": [{"value": value, "name": name} for value, name in values.items()],
                }
                for option, values in _OFFERED.items()
            ]
        }

    def _say(self, **frame: Any) -> None:
        with self._lock:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", **frame}) + "\n")
            sys.stdout.flush()

    def _fail(self, request: Any, message: str) -> None:
        self._say(id=request, error={"code": -32000, "message": message})

    def _update(self, session: str, update: str, **data: Any) -> None:
        said = {"sessionUpdate": update, **data}
        self._say(method="session/update", params={"sessionId": session, "update": said})

    def _talk(self, session: str) -> Path:
        return self._talks / f"{session}.jsonl"

    # -- a message -------------------------------------------------------------------------------

    def _cancel(self) -> None:
        self._cancelled = True
        if self._running:
            self._running.terminate()

    def _try(self, request: Any, params: dict[str, Any]) -> None:
        try:
            self._prompt(request, params)
        except Exception as exc:  # Without an answer kband would wait for minutes.
            self._fail(request, f"No se ha podido preguntar a Claude ({type(exc).__name__}).")
            raise

    def _prompt(self, request: Any, params: dict[str, Any]) -> None:
        session = params["sessionId"]
        goes_on = "--resume" if self._talk(session).is_file() else "--session-id"
        argv = [*self._command, goes_on, session]
        for option, value in self._chosen.get(session, {}).items():
            argv += [f"--{option}", value] if value != _DEFAULT else []
        message = {"role": "user", "content": [_block(part) for part in params["prompt"]]}
        with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as running:
            self._running = running
            if self._cancelled:  # Told to stop just before there was anything to stop.
                running.terminate()
            assert running.stdin and running.stdout
            try:
                sent = json.dumps({"type": "user", "message": message})
                running.stdin.write(sent.encode() + b"\n")
                running.stdin.close()
            except OSError:
                pass  # It ended already: what it said tells why.
            result = self._listen(session, running)
        self._running = None
        if self._cancelled:
            return self._say(id=request, result={"stopReason": "cancelled"})
        if result is None:
            return self._fail(request, f"Claude se ha cerrado (código {running.returncode}).")
        if result.get("is_error"):
            return self._fail(request, _why(result))
        reason = {"max_tokens": "max_tokens", "refusal": "refusal"}.get(result.get("stop_reason"))
        usage = {"totalTokens": _tokens(result.get("usage") or {})}
        return self._say(id=request, result={"stopReason": reason or "end_turn", "usage": usage})

    def _listen(self, session: str, running: subprocess.Popen[bytes]) -> dict[str, Any] | None:
        """Tell what it does as it happens. How it ended, or None if it did not say."""
        result, message, used = None, "", 0
        assert running.stdout
        for line in running.stdout:
            try:
                event = json.loads(line)
                kind = event.get("type")
            except (ValueError, AttributeError):
                continue
            if kind == "result":
                result = event
                models = (event.get("modelUsage") or {}).values()
                size = max((m.get("contextWindow") or 0 for m in models), default=0)
                if used and size and not event.get("is_error"):
                    self._update(session, "usage_update", used=used, size=size)
            elif kind == "stream_event":
                event = event["event"]
                if event["type"] == "message_start":
                    message = event["message"].get("id", "")
                    used = _tokens(event["message"].get("usage") or {}) or used
                elif event["type"] == "content_block_delta":
                    self._delta(session, message, event.get("delta") or {})
            elif kind in ("assistant", "user"):
                content = event["message"].get("content")
                for part in content if isinstance(content, list) else ():
                    self._tool(session, part)
        return result

    def _delta(self, session: str, message: str, delta: dict[str, Any]) -> None:
        for field, kind in (("text", "agent_message_chunk"), ("thinking", "agent_thought_chunk")):
            if delta.get(field):
                text = {"type": "text", "text": delta[field]}
                self._update(session, kind, messageId=message, content=text)

    def _tool(self, session: str, part: dict[str, Any]) -> None:
        if part.get("type") == "tool_use":
            given = part.get("input") or {}
            where = given.get("file_path") or given.get("path")
            # Of a command, only what it is for: written out, it may carry a secret.
            page = str(given.get("url") or "").split("?")[0]
            what = given.get("pattern") or given.get("query") or page or where
            what = what or given.get("description") or ""
            self._update(
                session,
                "tool_call",
                toolCallId=part["id"],
                title=str(what or part["name"]),  # The page already says that it reads.
                kind=_KINDS.get(part["name"], "other"),
                status="in_progress",
                locations=[{"path": where}] if where else [],
            )
        elif part.get("type") == "tool_result":
            status = "failed" if part.get("is_error") else "completed"
            self._update(session, "tool_call_update", toolCallId=part["tool_use_id"], status=status)


def _block(part: dict[str, Any]) -> dict[str, Any]:
    if part["type"] != "image":
        return {"type": "text", "text": part["text"]}
    source = {"type": "base64", "media_type": part["mimeType"], "data": part["data"]}
    return {"type": "image", "source": source}


def _tokens(usage: dict[str, Any]) -> int:
    names = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    return sum(usage.get(name) or 0 for name in (*names, "output_tokens"))


def _why(result: dict[str, Any]) -> str:
    said = str(result.get("result") or "; ".join(map(str, result.get("errors") or [])))
    if _NO_ACCOUNT.search(said):
        return "Authentication required"
    return said or "Claude se ha detenido sin decir por qué."


if __name__ == "__main__":
    Bridge(Path(sys.argv[1]), json.loads(sys.argv[2])).serve()
