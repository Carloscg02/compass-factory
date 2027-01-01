"""Headless CLI adapter for Antigravity (`agy`) implementing AgentRunnerPort."""

from __future__ import annotations

import json
from typing import Any

from compass_factory.adapters.runner_common import (
    DEFAULT_COOLDOWN_SEC,
    ParsedCliPayload,
    run_cli_command,
    safe_float,
    safe_int,
    turn_prompt,
)
from compass_factory.core.models import RunRequest, RunResult


def _parse_agy_stdout(stdout: str) -> ParsedCliPayload:
    stripped = stdout.strip()
    if not stripped:
        return ParsedCliPayload("", 0, 0, 0, 0.0, False, None)

    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        return ParsedCliPayload(stripped, 0, 0, 0, 0.0, False, None)

    if not isinstance(payload, dict):
        return ParsedCliPayload(stripped, 0, 0, 0, 0.0, False, None)

    output = ""
    for key in ("response", "text", "output", "content"):
        val = payload.get(key)
        if isinstance(val, str):
            output = val
            break

    usage_raw = payload.get("usage")
    if not isinstance(usage_raw, dict):
        usage_raw = payload.get("stats")
    usage: dict[str, Any] = usage_raw if isinstance(usage_raw, dict) else {}

    input_tokens = safe_int(usage.get("input_tokens"))
    output_tokens = safe_int(usage.get("output_tokens"))
    cache_read = usage.get("cache_read_tokens")
    cached_tokens = safe_int(
        cache_read if cache_read is not None else usage.get("cached_tokens")
    )
    cost_usd = safe_float(
        payload.get("cost_usd") if payload.get("cost_usd") is not None else usage.get("cost_usd")
    )

    status_str = str(payload.get("status", "")).upper()
    raw_error = payload.get("error")
    is_error = status_str == "ERROR" or bool(raw_error)
    error_message: str | None = None
    if raw_error:
        error_message = str(raw_error)
    elif status_str == "ERROR":
        error_message = "agy returned status ERROR"

    session_id = payload.get("conversation_id")
    return ParsedCliPayload(
        output=output,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        cost_usd=cost_usd,
        is_error=is_error,
        error_message=error_message,
        session_id=session_id if isinstance(session_id, str) and session_id else None,
    )


class AgyCliRunner:
    """AgentRunnerPort adapter invoking the `agy` CLI in headless JSON mode."""

    name: str = "agy"

    def __init__(
        self,
        binary: str = "agy",
        default_cooldown_sec: int = DEFAULT_COOLDOWN_SEC,
    ) -> None:
        self._binary = binary
        self._default_cooldown_sec = default_cooldown_sec

    @property
    def default_cooldown_sec(self) -> int:
        """Default cooldown delay in seconds for rate-limited turns."""
        return self._default_cooldown_sec

    def parse_stdout(self, stdout: str) -> ParsedCliPayload:
        """Parse raw `agy` JSON stdout into a normalized ParsedCliPayload."""
        return _parse_agy_stdout(stdout)

    def build_command(self, request: RunRequest) -> list[str]:
        """Build CLI argument vector for `agy` honoring read_only and model defaults."""
        cmd = [self._binary, "-p", turn_prompt(request)]
        if request.session_id:
            cmd.extend(["--conversation", request.session_id])
        model = request.model.strip()
        if model and model != "default":
            cmd.extend(["--model", model])
        cmd.extend(["--output-format", "json", "--print-timeout", f"{request.timeout_sec}s"])
        # Its sandbox cannot start in the container. Then it asks before each command and, as
        # nobody answers, it cancels the turn. There the mount already protects the project.
        if request.read_only and not request.write_protected:
            cmd.append("--sandbox")
        else:
            cmd.append("--dangerously-skip-permissions")
        return cmd

    def run(self, request: RunRequest) -> RunResult:
        """Execute a headless turn via `agy` and return normalized RunResult."""
        return run_cli_command(
            runner_name=self.name,
            binary=self._binary,
            cmd=self.build_command(request),
            request=request,
            parser=self.parse_stdout,
            default_cooldown_sec=self._default_cooldown_sec,
        )
