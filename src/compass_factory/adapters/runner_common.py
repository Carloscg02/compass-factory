"""Shared subprocess execution and deterministic cooldown detection for CLI runners."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import IO, Any, Protocol, runtime_checkable

from compass_factory.core.early_feedback import EVENT_MARK, is_event
from compass_factory.core.models import RunRequest, RunResult, RunStatus
from compass_factory.core.quota import COOLDOWN_SIGNAL_RE, is_hard_quota_exhausted

DEFAULT_COOLDOWN_SEC = 900
DEFAULT_MAX_QUOTA_STREAM_HITS = 4

SECRET_ENV_DENYLIST: frozenset[str] = frozenset(
    {
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "GH_ENTERPRISE_TOKEN",
        "GITHUB_ENTERPRISE_TOKEN",
        "GH_HOST",
        "GH_CONFIG_DIR",
        "GIT_ASKPASS",
        "SSH_ASKPASS",
        "SSH_AUTH_SOCK",
        "GIT_SSH_COMMAND",
        "GIT_SSH",
        "COMPASS_WEB_TOKEN",
        "COMPASS_TELEGRAM_BOT_TOKEN",
        "TELEGRAM_BOT_TOKEN",
        "GITLAB_TOKEN",
        "GL_TOKEN",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_PARAMETERS",
    }
)
_DENIED_ENV_PREFIXES: tuple[str, ...] = (
    "GIT_CONFIG_KEY_",
    "GIT_CONFIG_VALUE_",
)
_ISOLATED_GH_CONFIG_LOCK = threading.Lock()
_ISOLATED_GH_CONFIG_DIR: tempfile.TemporaryDirectory[str] | None = None


def is_denied_env_key(key: str) -> bool:
    """Return True if an environment variable name can leak or bypass merge governance."""
    upper = key.strip().upper()
    if not upper:
        return False
    return upper in SECRET_ENV_DENYLIST or upper.startswith(_DENIED_ENV_PREFIXES)


def _get_isolated_gh_config_dir() -> str:
    """Return a lazily created empty directory used to isolate gh CLI config in child processes."""
    global _ISOLATED_GH_CONFIG_DIR
    with _ISOLATED_GH_CONFIG_LOCK:
        if _ISOLATED_GH_CONFIG_DIR is None or not Path(_ISOLATED_GH_CONFIG_DIR.name).is_dir():
            isolated = tempfile.TemporaryDirectory(prefix="compass-isolated-gh-")
            os.chmod(isolated.name, 0o500)
            _ISOLATED_GH_CONFIG_DIR = isolated
        return _ISOLATED_GH_CONFIG_DIR.name


def sanitize_subprocess_env(
    env: dict[str, str],
    *,
    isolate_gh_config: bool = True,
) -> dict[str, str]:
    """Strip governance-bypassing credentials/git-config vars and disable interactive prompts."""
    cleaned = {key: value for key, value in env.items() if not is_denied_env_key(key)}
    cleaned["GIT_TERMINAL_PROMPT"] = "0"
    if isolate_gh_config:
        cleaned["GH_CONFIG_DIR"] = _get_isolated_gh_config_dir()
    return cleaned

_COOLDOWN_SIGNAL_RE = COOLDOWN_SIGNAL_RE

_RETRY_AFTER_RE = re.compile(
    r"retry[-_\s]?after[:\s=]+(\d+)\s*"
    r"(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)?\b",
    re.IGNORECASE,
)

_JSON_DOCUMENT_RE = re.compile(r"\{|\[\s*[\[{\]\"]")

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
    aborted_early: bool = False
    check_events: tuple[str, ...] = ()


def _build_execution_env(
    cwd: Path,
    env_overrides: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build sanitized subprocess env ensuring worktree .venv and user CLI bins are in PATH."""
    env = os.environ.copy()
    if env_overrides:
        env.update(env_overrides)
    env = sanitize_subprocess_env(env, isolate_gh_config=True)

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
    on_output_line: Callable[[str, str], None] | None,
    on_watch_line: Callable[[str, str], None] | None = None,
    events: list[str] | None = None,
) -> None:
    """Read lines from a child process pipe until EOF without crashing on callback errors."""
    if stream is None:
        return
    try:
        for raw_line in iter(stream.readline, ""):
            before, _, event = raw_line.partition(EVENT_MARK)
            if events is not None and is_event(event):
                # Set apart before anyone looks for errors or quotas in the text of a defect.
                events.append(event)
                if not before:
                    continue
                raw_line = before + "\n"
            chunks.append(raw_line)
            clean_line = raw_line.rstrip("\r\n")
            if on_watch_line is not None:
                try:
                    on_watch_line(stream_name, clean_line)
                except Exception:
                    pass
            if on_output_line is not None:
                try:
                    on_output_line(stream_name, clean_line)
                except Exception:
                    pass
    except ValueError:
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass


def _update_json_depth(
    line: str,
    depth: int,
    in_string: bool,
    escaped: bool,
) -> tuple[int, bool, bool]:
    for ch in line:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
    return depth, in_string, escaped


def _make_quota_line_watcher(
    abort_event: threading.Event,
    *,
    max_quota_stream_hits: int,
) -> Callable[[str, str], None]:
    """Return a thread-safe stream callback aborting on hard quota or consecutive 429 loops."""
    lock = threading.Lock()
    consecutive_hits = 0
    json_depth = 0
    json_in_string = False
    json_escaped = False

    def _reset_hits() -> None:
        nonlocal consecutive_hits
        with lock:
            consecutive_hits = 0

    def _watch(stream_name: str, line: str) -> None:
        nonlocal consecutive_hits, json_depth, json_in_string, json_escaped
        stripped = line.strip()
        if not stripped:
            return
        if stream_name == "stdout":
            if json_depth > 0:
                json_depth, json_in_string, json_escaped = _update_json_depth(
                    stripped, json_depth, json_in_string, json_escaped
                )
                if json_depth <= 0:
                    json_depth = 0
                    json_in_string = False
                    json_escaped = False
                    _reset_hits()
                return
            if stripped.startswith(("{", "[")):
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError:
                    d, s, e = _update_json_depth(stripped, 0, False, False)
                    if d > 0:
                        json_depth, json_in_string, json_escaped = d, s, e
                    return
                if isinstance(parsed, dict) and _is_explicit_error_obj(parsed):
                    check_text = stripped
                elif isinstance(parsed, list):
                    matched = [
                        json.dumps(item)
                        for item in parsed
                        if isinstance(item, dict) and _is_explicit_error_obj(item)
                    ]
                    if not matched:
                        _reset_hits()
                        return
                    check_text = "\n".join(matched)
                else:
                    _reset_hits()
                    return
            else:
                check_text = stripped
        else:
            check_text = stripped

        if is_hard_quota_exhausted(check_text):
            abort_event.set()
            return
        if _COOLDOWN_SIGNAL_RE.search(check_text):
            with lock:
                consecutive_hits += 1
                if consecutive_hits >= max(1, max_quota_stream_hits):
                    abort_event.set()
            return
        _reset_hits()

    return _watch


def execute_subprocess(
    cmd: list[str],
    cwd: Path,
    timeout_sec: int,
    env_overrides: dict[str, str] | None = None,
    on_output_line: Callable[[str, str], None] | None = None,
    *,
    abort_on_quota_loop: bool = False,
    max_quota_stream_hits: int = DEFAULT_MAX_QUOTA_STREAM_HITS,
    collect_checks: bool = False,
) -> SubprocessOutcome:
    """Run a CLI command in an isolated process group with strict timeout cleanup.

    With collect_checks, the events of the checks made while it edits are set apart from its errors.
    """
    env = _build_execution_env(cwd=cwd, env_overrides=env_overrides)
    use_stream_threads = on_output_line is not None or abort_on_quota_loop or collect_checks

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
            bufsize=1 if use_stream_threads else -1,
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

    if not use_stream_threads:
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

    abort_event = threading.Event()
    watcher = (
        _make_quota_line_watcher(abort_event, max_quota_stream_hits=max_quota_stream_hits)
        if abort_on_quota_loop
        else None
    )
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []
    events: list[str] = []
    collected = events if collect_checks else None
    stdout_reader = threading.Thread(
        target=_drain_stream_lines,
        args=(proc.stdout, "stdout", stdout_chunks, on_output_line, watcher),
        daemon=True,
    )
    stderr_reader = threading.Thread(
        target=_drain_stream_lines,
        args=(proc.stderr, "stderr", stderr_chunks, on_output_line, watcher, collected),
        daemon=True,
    )
    stdout_reader.start()
    stderr_reader.start()

    deadline = start + max(0.0, float(timeout_sec))
    timed_out = False
    aborted_early = False
    while True:
        if abort_event.is_set():
            aborted_early = True
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            break
        try:
            proc.wait(timeout=min(0.05, remaining))
            break
        except subprocess.TimeoutExpired:
            continue

    if aborted_early or timed_out:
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
        if aborted_early:
            return SubprocessOutcome(
                exit_code=-9,
                stdout="".join(stdout_chunks),
                stderr="".join(stderr_chunks),
                check_events=tuple(events),
                duration_sec=time.monotonic() - start,
                timed_out=False,
                not_found=False,
                error="Aborted early: quota/rate-limit loop detected",
                aborted_early=True,
            )
        return SubprocessOutcome(
            exit_code=-1,
            stdout="".join(stdout_chunks),
            stderr="".join(stderr_chunks),
            check_events=tuple(events),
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
        check_events=tuple(events),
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
    for line in stripped.split("\n"):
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


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except json.JSONDecodeError:
        return False
    return True


def _provider_text(stdout: str) -> str:
    """Keep what the CLI itself reported, without the transcript of the agent.

    The JSON events of a transcript hold what the agent read and wrote. A project note about
    usage limits is not a limit, so only the explicit error events count, and the plain lines.
    """
    stripped = stdout.strip()
    lines = stripped.split("\n")  # Not splitlines: an event may hold other separators.
    if _JSON_DOCUMENT_RE.match(stripped) and (_is_json(stripped) or not _is_json(lines[0])):
        lines = []  # A single document, maybe cut halfway: none of its lines is plain text.
    plain = [line for line in lines if not line.lstrip().startswith("{")]
    return "\n".join([*plain, _extract_explicit_json_error(stripped) or ""]).strip()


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
        haystack = f"{stderr}\n{_provider_text(stdout)}"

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
    session_id: str | None = None


_RESUMED = (
    "You already worked on this task in this conversation and your changes are still in the "
    "workspace. They were rejected and the reason is in the message below, which otherwise repeats "
    "what you know. Do not explore the repository again. Reproduce only what failed, fix its cause "
    "and run that again with the related tests."
)


def turn_prompt(request: RunRequest) -> str:
    """The prompt, with a note when it reaches an agent that remembers the previous turn."""
    return f"{_RESUMED}\n\n{request.prompt}" if request.session_id else request.prompt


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


def _pick_cooldown_error_message(
    parsed_error: str | None,
    stderr: str,
    stdout: str,
    fallback: str | None,
) -> str:
    if parsed_error and parsed_error.strip():
        return parsed_error.strip()
    for text in (stderr, stdout):
        for line in text.splitlines():
            clean = line.strip()
            if clean and (is_hard_quota_exhausted(clean) or _COOLDOWN_SIGNAL_RE.search(clean)):
                return clean
    return (
        stderr.strip()
        or stdout.strip()
        or (fallback.strip() if fallback else "")
        or "Rate limit or quota exhausted"
    )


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
    result = _judge_outcome(
        outcome=outcome,
        runner_name=runner_name,
        binary=binary,
        request=request,
        parser=parser,
        default_cooldown_sec=default_cooldown_sec,
    )
    return replace(result, check_events=outcome.check_events) if outcome.check_events else result


def _judge_outcome(
    *,
    outcome: SubprocessOutcome,
    runner_name: str,
    binary: str,
    request: RunRequest,
    parser: Callable[[str], ParsedCliPayload],
    default_cooldown_sec: int,
) -> RunResult:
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

    parsed = parser(outcome.stdout)
    if outcome.aborted_early or outcome.timed_out:
        detected = detect_cooldown(
            stdout=outcome.stdout,
            stderr=outcome.stderr,
            exit_code=1,
            default_cooldown_sec=default_cooldown_sec,
        )
        reported = _provider_text(outcome.stdout)
        haystack = f"{outcome.stderr}\n{reported}"
        if outcome.aborted_early or detected is not None:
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
                retry_after_sec=detected if detected is not None else default_cooldown_sec,
                quota_exhausted=bool(outcome.aborted_early or is_hard_quota_exhausted(haystack)),
                error=_pick_cooldown_error_message(
                    parsed.error_message, outcome.stderr, reported, outcome.error
                ),
                runner=runner_name,
                model=request.model,
            )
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

    retry_after = detect_cooldown(
        stdout=outcome.stdout,
        stderr=outcome.stderr,
        exit_code=outcome.exit_code,
        default_cooldown_sec=default_cooldown_sec,
    )

    if retry_after is not None:
        reported = _provider_text(outcome.stdout)
        haystack = f"{outcome.stderr}\n{reported}"
        error_msg = (
            parsed.error_message
            or outcome.stderr.strip()
            or reported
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
            quota_exhausted=is_hard_quota_exhausted(haystack),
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
        session_id=parsed.session_id,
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
        "abort_on_quota_loop": True,
    }
    if request.on_output_line is not None:
        kwargs["on_output_line"] = request.on_output_line
    if request.post_edit_check is not None:
        kwargs["collect_checks"] = True
    outcome = execute_subprocess(**kwargs)
    return normalize_subprocess_outcome(
        outcome=outcome,
        runner_name=runner_name,
        binary=binary,
        request=request,
        parser=parser,
        default_cooldown_sec=default_cooldown_sec,
    )
