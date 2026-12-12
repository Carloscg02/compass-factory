"""Headless CLI adapter for OpenAI Codex (`codex exec --json`) implementing AgentRunnerPort."""

from __future__ import annotations

import json
from typing import Any

from compass_factory.adapters.runner_common import (
    DEFAULT_COOLDOWN_SEC,
    ParsedCliPayload,
    run_cli_command,
    safe_float,
    safe_int,
)
from compass_factory.core.models import RunRequest, RunResult


def _extract_codex_error_message(raw_error: Any) -> str:
    if isinstance(raw_error, dict):
        if raw_error.get("message"):
            return str(raw_error["message"])
        data = raw_error.get("data")
        if isinstance(data, dict) and data.get("message"):
            return str(data["message"])
    return str(raw_error)


def _extract_text_from_item(item: dict[str, Any]) -> list[str]:
    chunks: list[str] = []
    text = item.get("text")
    if isinstance(text, str):
        chunks.append(text)
        return chunks
    content = item.get("content")
    if isinstance(content, str):
        chunks.append(content)
        return chunks
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                chunks.append(block["text"])
    return chunks


def _extract_usage_metrics(event: dict[str, Any]) -> tuple[int, int, int, float]:
    usage_raw = event.get("usage")
    usage: dict[str, Any] = usage_raw if isinstance(usage_raw, dict) else {}
    in_tok = safe_int(usage.get("input_tokens"))
    out_tok = safe_int(usage.get("output_tokens"))
    cached_raw = usage.get("cached_input_tokens")
    if cached_raw is None:
        cached_raw = usage.get("cache_read_tokens")
    if cached_raw is None:
        cached_raw = usage.get("cached_tokens")
    cached_tok = safe_int(cached_raw)

    cost_raw = event.get("cost_usd")
    if cost_raw is None:
        cost_raw = event.get("total_cost_usd")
    if cost_raw is None:
        cost_raw = usage.get("cost_usd")
    return in_tok, out_tok, cached_tok, safe_float(cost_raw)


def _parse_codex_ndjson(stdout: str) -> ParsedCliPayload:
    text_chunks: list[str] = []
    input_tokens = 0
    output_tokens = 0
    cached_tokens = 0
    cost_usd = 0.0
    reconnect_message: str | None = None
    error_message: str | None = None
    json_events_seen = 0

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
        event_type = event.get("type")

        if event_type == "item.completed":
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") in {"agent_message", "message"}:
                # Codex emits progress updates as separate agent messages.
                # Only the last message belongs in the downstream stage prompt.
                if item.get("phase") != "commentary":
                    text_chunks = _extract_text_from_item(item)
        elif event_type == "message":
            text_chunks = _extract_text_from_item(event)
        elif event_type == "turn.completed":
            # A successful turn supersedes transient reconnect notifications.
            reconnect_message = None
            in_tok, out_tok, cached_tok, ev_cost = _extract_usage_metrics(event)
            input_tokens += in_tok
            output_tokens += out_tok
            cached_tokens += cached_tok
            cost_usd += ev_cost
        elif event_type in {"error", "turn.failed"} or event.get("error"):
            raw_err = event.get("error") or event.get("message")
            message = (
                _extract_codex_error_message(raw_err)
                if raw_err
                else f"codex emitted {event_type or 'error'} event"
            )
            if event_type == "error" and message.startswith("Reconnecting"):
                reconnect_message = message
            else:
                error_message = message

        if event_type != "turn.completed" and isinstance(event.get("usage"), dict):
            in_tok, out_tok, cached_tok, ev_cost = _extract_usage_metrics(event)
            input_tokens += in_tok
            output_tokens += out_tok
            cached_tokens += cached_tok
            cost_usd += ev_cost

    output = "\n".join(text_chunks) if json_events_seen > 0 else stdout.strip()
    error_message = error_message or reconnect_message
    if json_events_seen and not output.strip() and not error_message:
        error_message = "Codex returned no final message."
    return ParsedCliPayload(
        output=output,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
        cost_usd=cost_usd,
        is_error=error_message is not None or not output.strip(),
        error_message=error_message,
    )


class CodexCliRunner:
    """AgentRunnerPort adapter invoking `codex exec --json`."""

    name: str = "codex"

    def __init__(
        self,
        binary: str = "codex",
        default_cooldown_sec: int = DEFAULT_COOLDOWN_SEC,
    ) -> None:
        self._binary = binary
        self._default_cooldown_sec = default_cooldown_sec

    @property
    def default_cooldown_sec(self) -> int:
        """Default cooldown delay in seconds for rate-limited turns."""
        return self._default_cooldown_sec

    def parse_stdout(self, stdout: str) -> ParsedCliPayload:
        """Parse raw `codex` NDJSON stdout into a normalized ParsedCliPayload."""
        return _parse_codex_ndjson(stdout)

    def build_command(self, request: RunRequest) -> list[str]:
        """Build CLI argument vector for `codex` honoring sandbox, workspace, and model."""
        sandbox_mode = "read-only" if request.read_only else "workspace-write"
        cmd = [
            self._binary,
            "exec",
            "--json",
            "--ephemeral",
            "-C",
            str(request.workspace_dir),
            "--sandbox",
            sandbox_mode,
        ]
        model = request.model.strip()
        base_model, _, effort = model.rpartition("@")
        if base_model and effort in {"low", "medium", "high", "xhigh"}:
            model = base_model
            cmd.extend(["-c", f'model_reasoning_effort="{effort}"'])
        if model and model != "default":
            cmd.extend(["-m", model])
        cmd.extend(["--", request.prompt])
        return cmd

    def run(self, request: RunRequest) -> RunResult:
        """Execute a headless turn via `codex` and return normalized RunResult."""
        return run_cli_command(
            runner_name=self.name,
            binary=self._binary,
            cmd=self.build_command(request),
            request=request,
            parser=self.parse_stdout,
            default_cooldown_sec=self._default_cooldown_sec,
        )
