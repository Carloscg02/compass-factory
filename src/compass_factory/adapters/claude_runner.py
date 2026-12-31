"""Headless CLI adapter for Claude Code (`claude -p`) implementing AgentRunnerPort."""

from __future__ import annotations

import json
from typing import Any

from compass_factory.adapters.ruff_hook import HOOK_TIMEOUT_SEC, build_hook_command, with_events
from compass_factory.adapters.runner_common import (
    DEFAULT_COOLDOWN_SEC,
    ParsedCliPayload,
    run_cli_command,
    safe_float,
    safe_int,
)
from compass_factory.core.models import RunRequest, RunResult


def _first_non_none(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _extract_claude_error(payload: dict[str, Any], output: str) -> str:
    raw_error = payload.get("error")
    if isinstance(raw_error, dict) and raw_error.get("message"):
        return str(raw_error["message"])
    if raw_error:
        return str(raw_error)
    raw_errors = payload.get("errors")
    if isinstance(raw_errors, list) and raw_errors:
        return "; ".join(str(item) for item in raw_errors)
    if output.strip():
        return output.strip()
    subtype = str(payload.get("subtype", "")).strip()
    if subtype:
        return f"claude returned {subtype}"
    return "claude returned an error"


def _select_claude_payload_dict(decoded: Any) -> dict[str, Any] | None:
    """Select the terminal result dictionary from a single JSON object or event list."""
    if isinstance(decoded, dict):
        return decoded
    if isinstance(decoded, list):
        dicts = [item for item in decoded if isinstance(item, dict)]
        for item in reversed(dicts):
            if item.get("type") == "result":
                return item
        return dicts[-1] if dicts else None
    return None


def _parse_claude_stdout(stdout: str) -> ParsedCliPayload:
    stripped = stdout.strip()
    if not stripped:
        return ParsedCliPayload("", 0, 0, 0, 0.0, False, None)

    try:
        decoded = json.loads(stripped)
    except json.JSONDecodeError:
        return ParsedCliPayload(stripped, 0, 0, 0, 0.0, False, None)

    payload = _select_claude_payload_dict(decoded)
    if payload is None:
        return ParsedCliPayload(stripped, 0, 0, 0, 0.0, False, None)

    output = ""
    for key in ("result", "response", "text", "output", "content"):
        val = payload.get(key)
        if isinstance(val, str):
            output = val
            break

    usage_raw = payload.get("usage")
    usage: dict[str, Any] = usage_raw if isinstance(usage_raw, dict) else {}

    input_tokens = safe_int(usage.get("input_tokens"))
    output_tokens = safe_int(usage.get("output_tokens"))
    if (
        usage.get("cache_read_input_tokens") is not None
        or usage.get("cache_creation_input_tokens") is not None
    ):
        cached_tokens = safe_int(usage.get("cache_read_input_tokens")) + safe_int(
            usage.get("cache_creation_input_tokens")
        )
    else:
        cached_tokens = safe_int(
            _first_non_none(usage, "cache_read_tokens", "cached_tokens")
        )

    cost_raw = _first_non_none(payload, "total_cost_usd", "cost_usd")
    if cost_raw is None:
        cost_raw = usage.get("cost_usd")
    cost_usd = safe_float(cost_raw)

    subtype_str = str(payload.get("subtype", "")).lower()
    status_str = str(payload.get("status", "")).upper()
    is_error = (
        bool(payload.get("is_error"))
        or subtype_str.startswith("error")
        or status_str == "ERROR"
        or bool(payload.get("error"))
    )
    error_message = _extract_claude_error(payload, output) if is_error else None

    return ParsedCliPayload(
        output=output,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        cost_usd=cost_usd,
        is_error=is_error,
        error_message=error_message,
    )


class ClaudeCliRunner:
    """AgentRunnerPort adapter invoking `claude -p --output-format json`."""

    name: str = "claude"

    def __init__(
        self,
        binary: str = "claude",
        default_cooldown_sec: int = DEFAULT_COOLDOWN_SEC,
    ) -> None:
        self._binary = binary
        self._default_cooldown_sec = default_cooldown_sec

    @property
    def default_cooldown_sec(self) -> int:
        """Default cooldown delay in seconds for rate-limited turns."""
        return self._default_cooldown_sec

    def parse_stdout(self, stdout: str) -> ParsedCliPayload:
        """Parse raw `claude` JSON stdout into a normalized ParsedCliPayload."""
        return _parse_claude_stdout(stdout)

    def build_command(self, request: RunRequest) -> list[str]:
        """Build CLI argument vector for `claude` honoring read_only and model defaults."""
        cmd = [self._binary, "-p", request.prompt, "--output-format", "json"]
        model = request.model.strip()
        if model and model != "default":
            cmd.extend(["--model", model])
        if request.read_only:
            cmd.extend(["--permission-mode", "plan"])
        else:
            cmd.append("--dangerously-skip-permissions")
        check = request.post_edit_check
        if check is not None and check.check == "ruff" and not request.read_only:
            settings = {
                "hooks": {
                    "PostToolUse": [
                        {
                            "matcher": "^(Write|Edit)$",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": build_hook_command(
                                        str(request.workspace_dir.absolute()), check.binary
                                    ),
                                    "timeout": HOOK_TIMEOUT_SEC,
                                }
                            ],
                        }
                    ]
                }
            }
            cmd.extend(["--settings", json.dumps(settings, separators=(",", ":"))])
            return with_events(cmd)
        return cmd

    def run(self, request: RunRequest) -> RunResult:
        """Execute a headless turn via `claude` and return normalized RunResult."""
        return run_cli_command(
            runner_name=self.name,
            binary=self._binary,
            cmd=self.build_command(request),
            request=request,
            parser=self.parse_stdout,
            default_cooldown_sec=self._default_cooldown_sec,
        )
