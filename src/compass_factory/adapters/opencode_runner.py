"""Headless CLI adapter for OpenCode (`opencode`) implementing AgentRunnerPort."""

from __future__ import annotations

import json
from typing import Any

from compass_factory.adapters.opencode_ruff_plugin import build_plugin
from compass_factory.adapters.ruff_hook import with_events
from compass_factory.adapters.runner_common import (
    DEFAULT_COOLDOWN_SEC,
    ParsedCliPayload,
    run_cli_command,
    safe_float,
    safe_int,
    turn_prompt,
)
from compass_factory.core.models import RunRequest, RunResult


def _extract_error_message(raw_error: Any) -> str:
    if isinstance(raw_error, dict):
        data = raw_error.get("data")
        if isinstance(data, dict) and data.get("message"):
            return str(data["message"])
        if raw_error.get("message"):
            return str(raw_error["message"])
    return str(raw_error)


def _parse_opencode_ndjson(stdout: str) -> ParsedCliPayload:
    text_chunks: list[str] = []
    input_tokens = 0
    output_tokens = 0
    cached_tokens = 0
    cost_usd = 0.0
    is_error = False
    error_message: str | None = None
    json_events_seen = 0
    session_id: str | None = None

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue

        json_events_seen += 1
        if isinstance(event.get("sessionID"), str):
            session_id = event["sessionID"]
        event_type = event.get("type")
        part = event.get("part")
        part_dict = part if isinstance(part, dict) else {}

        if event_type == "text":
            text_val = part_dict.get("text")
            if isinstance(text_val, str):
                text_chunks.append(text_val)
        elif event_type == "step_finish":
            tokens = part_dict.get("tokens")
            if isinstance(tokens, dict):
                input_tokens += safe_int(tokens.get("input"))
                output_tokens += safe_int(tokens.get("output"))
                cache = tokens.get("cache")
                if isinstance(cache, dict):
                    cached_tokens += safe_int(cache.get("read"))
            cost_usd += safe_float(part_dict.get("cost"))
        elif event_type == "error" or event.get("error"):
            is_error = True
            raw_err = event.get("error") or part_dict.get("error") or event.get("message")
            if raw_err:
                error_message = _extract_error_message(raw_err)
            elif error_message is None:
                error_message = "opencode emitted error event"

        usage = event.get("usage")
        if isinstance(usage, dict) and event_type != "step_finish":
            input_tokens += safe_int(usage.get("input_tokens"))
            output_tokens += safe_int(usage.get("output_tokens"))
            cache_read = usage.get("cache_read_tokens")
            cached_tokens += safe_int(
                cache_read if cache_read is not None else usage.get("cached_tokens")
            )
            cost_usd += safe_float(usage.get("cost_usd"))

    output = "".join(text_chunks) if json_events_seen > 0 else stdout.strip()
    return ParsedCliPayload(
        output=output,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        cost_usd=cost_usd,
        is_error=is_error,
        error_message=error_message,
        session_id=session_id,
    )


class OpenCodeCliRunner:
    """AgentRunnerPort adapter invoking `opencode run --format json`."""

    name: str = "opencode"

    def __init__(
        self,
        binary: str = "opencode",
        default_cooldown_sec: int = DEFAULT_COOLDOWN_SEC,
    ) -> None:
        self._binary = binary
        self._default_cooldown_sec = default_cooldown_sec

    @property
    def default_cooldown_sec(self) -> int:
        """Default cooldown delay in seconds for rate-limited turns."""
        return self._default_cooldown_sec

    def parse_stdout(self, stdout: str) -> ParsedCliPayload:
        """Parse raw `opencode` NDJSON stdout into a normalized ParsedCliPayload."""
        return _parse_opencode_ndjson(stdout)

    def build_command(self, request: RunRequest) -> list[str]:
        """Build CLI argument vector for `opencode` honoring dir, read_only, and model defaults."""
        cmd = [
            self._binary,
            "run",
            "--format",
            "json",
            "--dir",
            str(request.workspace_dir),
        ]
        if not request.read_only:
            cmd.append("--auto")
        model = request.model.strip()
        if model and model != "default":
            cmd.extend(["-m", model])
        if request.session_id:
            cmd.extend(["--session", request.session_id])
        cmd.append(turn_prompt(request))
        check = request.post_edit_check
        if check is not None and check.check == "ruff" and not request.read_only:
            plugin = build_plugin(str(request.workspace_dir.absolute()), check.binary)
            return with_events(cmd, plugin)
        return cmd

    def run(self, request: RunRequest) -> RunResult:
        """Execute a headless turn via `opencode` and return normalized RunResult."""
        return run_cli_command(
            runner_name=self.name,
            binary=self._binary,
            cmd=self.build_command(request),
            request=request,
            parser=self.parse_stdout,
            default_cooldown_sec=self._default_cooldown_sec,
        )
