"""Subprocess adapter for installation-authorized read-only operational probes."""

from __future__ import annotations

import os
import subprocess
import tempfile
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from compass_factory.adapters.docker_runner import SECRET_ENV_DENYLIST
from compass_factory.core.models import OperationalProbeConfig, OperationalProbeResult
from compass_factory.core.operational_context import sanitize_operational_text

_SAFE_PROBE_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TERM",
    "TZ",
    "SYSTEMROOT",
    "COMSPEC",
    "NO_COLOR",
)
_SHELL_EXECUTABLES: frozenset[str] = frozenset(
    {"sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "cmd.exe", "powershell", "pwsh"}
)
_SHELL_EXEC_FLAGS: frozenset[str] = frozenset({"-c", "-lc", "/c"})


def is_shell_wrapper_command(command: Sequence[str]) -> bool:
    """Return True if an argv sequence attempts to launch an inline shell wrapper."""
    if not command:
        return False
    exe_name = PurePosixPath(command[0].replace("\\", "/")).name.lower()
    if exe_name not in _SHELL_EXECUTABLES:
        return False
    return any(arg.strip().lower() in _SHELL_EXEC_FLAGS for arg in command[1:])


def build_sanitized_probe_env(
    neutral_dir: Path,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build a strictly whitelisted environment with neutral HOME/TMPDIR and zero secrets."""
    source = os.environ if base_env is None else base_env
    sanitized: dict[str, str] = {}
    for key in _SAFE_PROBE_ENV_KEYS:
        if key in source and key not in SECRET_ENV_DENYLIST:
            sanitized[key] = source[key]
    neutral_str = str(neutral_dir)
    sanitized["HOME"] = neutral_str
    sanitized["TMPDIR"] = neutral_str
    sanitized["TEMP"] = neutral_str
    sanitized["TMP"] = neutral_str
    return sanitized


def _truncate_utf8(raw_text: str, max_bytes: int) -> str:
    encoded = raw_text.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return raw_text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


class SubprocessOperationalProbe:
    """Execute authorized read-only probes with sanitized env, neutral cwd, and bounded time."""

    def run_probe(
        self,
        probe: OperationalProbeConfig,
        *,
        max_timeout_sec: int | None = None,
    ) -> OperationalProbeResult:
        now_iso = datetime.now(UTC).isoformat()
        if not probe.command or any(not arg or "\x00" in arg for arg in probe.command):
            return OperationalProbeResult(
                probe_id=probe.id,
                ok=False,
                error="Operational probe command must be a non-empty literal argv list.",
                observed_at=now_iso,
            )
        if is_shell_wrapper_command(probe.command):
            return OperationalProbeResult(
                probe_id=probe.id,
                ok=False,
                error="Operational probe command must not invoke a shell wrapper.",
                observed_at=now_iso,
            )

        effective_timeout = probe.timeout_sec
        if max_timeout_sec is not None:
            effective_timeout = min(effective_timeout, max_timeout_sec)
        effective_timeout = max(1, int(effective_timeout))
        max_bytes = max(64, int(probe.max_output_bytes))

        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="compass-ops-probe-") as tmp_dir:
            neutral_dir = Path(tmp_dir)
            env = build_sanitized_probe_env(neutral_dir)
            try:
                proc = subprocess.run(
                    list(probe.command),
                    cwd=neutral_dir,
                    env=env,
                    shell=False,
                    capture_output=True,
                    text=True,
                    timeout=effective_timeout,
                )
            except subprocess.TimeoutExpired:
                return OperationalProbeResult(
                    probe_id=probe.id,
                    ok=False,
                    error=f"Operational probe timed out after {effective_timeout}s.",
                    observed_at=now_iso,
                    duration_sec=time.monotonic() - started,
                )
            except OSError as exc:
                clean_err, reasons = sanitize_operational_text(str(exc))
                return OperationalProbeResult(
                    probe_id=probe.id,
                    ok=False,
                    error=clean_err,
                    observed_at=now_iso,
                    duration_sec=time.monotonic() - started,
                    redactions_applied=len(reasons),
                )

        duration = time.monotonic() - started
        raw_out = _truncate_utf8(proc.stdout or "", max_bytes)
        raw_err = _truncate_utf8(proc.stderr or "", max_bytes)
        clean_out, r_out = sanitize_operational_text(raw_out)
        clean_err, r_err = sanitize_operational_text(raw_err)
        redactions = len(r_out) + len(r_err)

        if proc.returncode != 0:
            err_detail = clean_err.strip() or clean_out.strip() or f"exit_code={proc.returncode}"
            return OperationalProbeResult(
                probe_id=probe.id,
                ok=False,
                error=err_detail,
                observed_at=now_iso,
                duration_sec=duration,
                redactions_applied=redactions,
            )

        return OperationalProbeResult(
            probe_id=probe.id,
            ok=True,
            value=clean_out.strip(),
            observed_at=now_iso,
            duration_sec=duration,
            redactions_applied=redactions,
        )
