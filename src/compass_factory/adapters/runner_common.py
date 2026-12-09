"""Shared subprocess execution and deterministic cooldown detection for CLI runners."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Protocol, runtime_checkable

from compass_factory.core.models import RunRequest, RunResult, RunStatus

DEFAULT_COOLDOWN_SEC = 900

_COOLDOWN_SIGNAL_RE = re.compile(
    r"(?:\b429\b|rate[-_\s]?limit|too\s+many\s+requests|"
    r"quota\s+exceeded|resource_exhausted|window\s+exhausted|try\s+again\s+in)",
    re.IGNORECASE,
)

_RETRY_AFTER_RE = re.compile(
    r"retry[-_\s]?after[:\s=]+(\d+)\s*"
    r"(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)?\b",
    re.IGNORECASE,
)

_DURATION_PHRASE_RE = re.compile(
    r"(?:try\s+again|retry|reset|wait)\s+(?:in|after)\s+(\d+)\s*"
    r"(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class SubprocessOutcome:
    """Raw subprocess execution outcome prior to runner-specific payload parsing."""

    exit_code: int
    stdout: str
    stderr: str
    duration_sec: float
    timed_out: bool
    not_found: bool
    error: str | None


def _build_execution_env(
    cwd: Path,
    env_overrides: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build subprocess environment ensuring worktree .venv and user CLI bins are in PATH."""
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)

    current_path = env.get("PATH", "")
    path_parts = [part for part in current_path.split(os.pathsep) if part]
    candidate_bins = (
        str(cwd / ".venv" / "bin"),
        str(Path.home() / ".local" / "bin"),
        str(Path.home() / ".opencode" / "bin"),
    )
    for bin_dir in candidate_bins:
        if bin_dir not in path_parts:
            path_parts.append(bin_dir)
    env["PATH"] = os.pathsep.join(path_parts)
    return env


def _drain_stream_lines(
    stream: IO[str] | None,
    stream_name: str,
    chunks: list[str],
    on_output_line: Callable[[str, str], None],
) -> None:
    """Read lines from a child process pipe until EOF without crashing on callback errors."""
    if stream is None:
        return
    try:
        for raw_line in iter(stream.readline, ""):
            chunks.append(raw_line)
            try:
                on_output_line(stream_name, raw_line.rstrip("\r\n"))
            except Exception:
                pass
    except ValueError:
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass


def execute_subprocess(
    cmd: list[str],
    cwd: Path,
    timeout_sec: int,
    env_overrides: dict[str, str] | None = None,
    on_output_line: Callable[[str, str], None] | None = None,
) -> SubprocessOutcome:
    """Run a CLI command in an isolated process group with strict timeout cleanup."""
    env = _build_execution_env(cwd=cwd, env_overrides=env_overrides)

    start = time.monotonic()
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            bufsize=1 if on_output_line is not None else -1,
            start_new_session=True,
        )
    except FileNotFoundError as exc:
        return SubprocessOutcome(
            exit_code=127,
            stdout="",
            stderr="",
            duration_sec=time.monotonic() - start,
            timed_out=False,
            not_found=True,
            error=str(exc),
        )

    if on_output_line is None:
        try:
            stdout, stderr = proc.communicate(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = proc.communicate()
            return SubprocessOutcome(
                exit_code=-1,
                stdout=stdout or "",
                stderr=stderr or "",
                duration_sec=time.monotonic() - start,
                timed_out=True,
                not_found=False,
                error=f"Command timed out after {timeout_sec}s",
            )

        return SubprocessOutcome(
            exit_code=proc.returncode,
            stdout=stdout or "",
            stderr=stderr or "",
            duration_sec=time.monotonic() - start,
            timed_out=False,
            not_found=False,
            error=None,
        )

    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    stdout_reader = threading.Thread(
        target=_drain_stream_lines,
        args=(proc.stdout, "stdout", stdout_chunks, on_output_line),
        daemon=True,
    )
    stderr_reader = threading.Thread(
        target=_drain_stream_lines,
        args=(proc.stderr, "stderr", stderr_chunks, on_output_line),
        daemon=True,
    )
    stdout_reader.start()
    stderr_reader.start()

    try:
        proc.wait(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass
        stdout_reader.join(timeout=2.0)
        stderr_reader.join(timeout=2.0)
        return SubprocessOutcome(
            exit_code=-1,
            stdout="".join(stdout_chunks),
            stderr="".join(stderr_chunks),
            duration_sec=time.monotonic() - start,
            timed_out=True,
            not_found=False,
            error=f"Command timed out after {timeout_sec}s",
        )

    stdout_reader.join()
    stderr_reader.join()
    return SubprocessOutcome(
        exit_code=proc.returncode,
        stdout="".join(stdout_chunks),
        stderr="".join(stderr_chunks),
        duration_sec=time.monotonic() - start,
        timed_out=False,
        not_found=False,
        error=None,
    )


def _is_explicit_error_obj(obj: dict[str, Any]) -> bool:
    """Return True if a parsed JSON object represents an explicit CLI error envelope."""
    return (
        str(obj.get("status", "")).upper() == "ERROR"
        or bool(obj.get("error"))
        or bool(obj.get("is_error"))
        or str(obj.get("subtype", "")).lower().startswith("error")
        or obj.get("type") in {"error", "turn.failed"}
    )


def _extract_explicit_json_error(stdout: str) -> str | None:
    """Return error payload text when stdout is an explicit JSON/NDJSON error object."""
    stripped = stdout.strip()
    if not stripped:
        return None

    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict) and _is_explicit_error_obj(parsed):
            return stripped
        if isinstance(parsed, list):
            matched = [
                json.dumps(item)
                for item in parsed
                if isinstance(item, dict) and _is_explicit_error_obj(item)
            ]
            if matched:
                return "\n".join(matched)
    except json.JSONDecodeError:
        pass

    error_lines: list[str] = []
    for line in stripped.splitlines():
        candidate = line.strip()
        if not candidate or not candidate.startswith("{"):
            continue
        try:
            obj = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and _is_explicit_error_obj(obj):
            error_lines.append(candidate)
    return "\n".join(error_lines) if error_lines else None


def _unit_multiplier(unit: str | None) -> int:
    if not unit:
        return 1
    first = unit[0].lower()
    if first == "h":
        return 3600
    if first == "m":
        return 60
    return 1


def detect_cooldown(
    stdout: str,
    stderr: str,
    exit_code: int,
    default_cooldown_sec: int = DEFAULT_COOLDOWN_SEC,
) -> int | None:
    """Detect rate-limit/quota exhaustion signals and extract retry delay in seconds."""
    if exit_code == 0:
        explicit_err = _extract_explicit_json_error(stdout)
        if explicit_err is None:
            return None
        haystack = f"{stderr}\n{explicit_err}"
    else:
        haystack = f"{stderr}\n{stdout}"

    if not _COOLDOWN_SIGNAL_RE.search(haystack):
        return None

    for pattern in (_RETRY_AFTER_RE, _DURATION_PHRASE_RE):
        match = pattern.search(haystack)
        if match:
            amount = int(match.group(1))
            unit = match.group(2)
            seconds = amount * _unit_multiplier(unit)
            if seconds > 0:
                return seconds

    return default_cooldown_sec


def safe_int(value: Any) -> int:
    """Coerce a JSON metric field to int, returning 0 for missing or invalid values."""
    if value is None or isinstance(value, bool):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def safe_float(value: Any) -> float:
    """Coerce a JSON cost field to float, returning 0.0 for missing or invalid values."""
    if value is None or isinstance(value, bool):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


@dataclass(frozen=True, slots=True)
class ParsedCliPayload:
    """Normalized fields parsed from a CLI runner's stdout."""

    output: str
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    cost_usd: float
    is_error: bool
    error_message: str | None


@runtime_checkable
class CliAgentRunnerProtocol(Protocol):
    """Contract for headless CLI runners wrap-able by DockerAgentRunner."""

    name: str

    @property
    def default_cooldown_sec(self) -> int:
        """Default cooldown delay when a rate-limit signal lacks an explicit duration."""
        ...

    def build_command(self, request: RunRequest) -> list[str]:
        """Build CLI argument vector for the target runner."""
        ...

    def parse_stdout(self, stdout: str) -> ParsedCliPayload:
        """Parse runner-specific stdout payload into normalized metrics and text."""
        ...

    def run(self, request: RunRequest) -> RunResult:
        """Execute the agent turn and return a normalized RunResult."""
        ...


def normalize_subprocess_outcome(
    *,
    outcome: SubprocessOutcome,
    runner_name: str,
    binary: str,
    request: RunRequest,
    parser: Callable[[str], ParsedCliPayload],
    default_cooldown_sec: int = DEFAULT_COOLDOWN_SEC,
) -> RunResult:
    """Normalize a raw SubprocessOutcome into RunResult with cooldown and payload parsing."""
    if outcome.not_found:
        return RunResult(
            status=RunStatus.ERROR,
            exit_code=127,
            output="",
            raw_stdout=outcome.stdout,
            raw_stderr=outcome.stderr,
            duration_sec=outcome.duration_sec,
            error=f"Runner binary '{binary}' not found: {outcome.error}",
            runner=runner_name,
            model=request.model,
        )

    if outcome.timed_out:
        return RunResult(
            status=RunStatus.TIMEOUT,
            exit_code=-1,
            output="",
            raw_stdout=outcome.stdout,
            raw_stderr=outcome.stderr,
            duration_sec=outcome.duration_sec,
            error=outcome.error,
            runner=runner_name,
            model=request.model,
        )

    parsed = parser(outcome.stdout)
    retry_after = detect_cooldown(
        stdout=outcome.stdout,
        stderr=outcome.stderr,
        exit_code=outcome.exit_code,
        default_cooldown_sec=default_cooldown_sec,
    )

    if retry_after is not None:
        error_msg = (
            parsed.error_message
            or outcome.stderr.strip()
            or outcome.stdout.strip()
            or "Rate limit or quota exhausted"
        )
        return RunResult(
            status=RunStatus.COOLDOWN,
            exit_code=outcome.exit_code,
            output=parsed.output,
            raw_stdout=outcome.stdout,
            raw_stderr=outcome.stderr,
            duration_sec=outcome.duration_sec,
            input_tokens=parsed.input_tokens,
            output_tokens=parsed.output_tokens,
            cached_tokens=parsed.cached_tokens,
            cost_usd=parsed.cost_usd,
            retry_after_sec=retry_after,
            error=error_msg,
            runner=runner_name,
            model=request.model,
        )

    if outcome.exit_code != 0 or parsed.is_error:
        error_msg = (
            parsed.error_message
            or outcome.stderr.strip()
            or f"{runner_name} exited with code {outcome.exit_code}"
        )
        return RunResult(
            status=RunStatus.ERROR,
            exit_code=outcome.exit_code if outcome.exit_code != 0 else 1,
            output=parsed.output,
            raw_stdout=outcome.stdout,
            raw_stderr=outcome.stderr,
            duration_sec=outcome.duration_sec,
            input_tokens=parsed.input_tokens,
            output_tokens=parsed.output_tokens,
            cached_tokens=parsed.cached_tokens,
            cost_usd=parsed.cost_usd,
            error=error_msg,
            runner=runner_name,
            model=request.model,
        )

    return RunResult(
        status=RunStatus.SUCCESS,
        exit_code=outcome.exit_code,
        output=parsed.output,
        raw_stdout=outcome.stdout,
        raw_stderr=outcome.stderr,
        duration_sec=outcome.duration_sec,
        input_tokens=parsed.input_tokens,
        output_tokens=parsed.output_tokens,
        cached_tokens=parsed.cached_tokens,
        cost_usd=parsed.cost_usd,
        runner=runner_name,
        model=request.model,
    )


def run_cli_command(
    *,
    runner_name: str,
    binary: str,
    cmd: list[str],
    request: RunRequest,
    parser: Callable[[str], ParsedCliPayload],
    default_cooldown_sec: int = DEFAULT_COOLDOWN_SEC,
) -> RunResult:
    """Execute a CLI runner command and normalize timeout, cooldown, error, and success."""
    kwargs: dict[str, Any] = {
        "cmd": cmd,
        "cwd": request.workspace_dir,
        "timeout_sec": request.timeout_sec,
        "env_overrides": request.env_overrides,
    }
    if request.on_output_line is not None:
        kwargs["on_output_line"] = request.on_output_line
    outcome = execute_subprocess(**kwargs)
    return normalize_subprocess_outcome(
        outcome=outcome,
        runner_name=runner_name,
        binary=binary,
        request=request,
        parser=parser,
        default_cooldown_sec=default_cooldown_sec,
    )
