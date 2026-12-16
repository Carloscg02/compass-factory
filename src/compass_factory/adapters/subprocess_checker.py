"""Subprocess adapter implementing DeterministicCheckerPort."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

from compass_factory.adapters.runner_common import execute_subprocess
from compass_factory.core.models import (
    CommandCheckResult,
    StageCheckReport,
    VerificationCommands,
)

_ALIAS_MAP = {
    "test_cmd": "test_cmd",
    "lint_cmd": "lint_cmd",
    "e2e_cmd": "e2e_cmd",
    "worktree_setup_cmd": "worktree_setup_cmd",
}


def _resolve_command(entry: str, command_config: VerificationCommands) -> str | None:
    """Resolve a stage command alias or literal, returning None when disabled/N/A."""
    stripped = entry.strip()
    if not stripped:
        return None
    attr_name = _ALIAS_MAP.get(stripped)
    resolved = getattr(command_config, attr_name) if attr_name is not None else stripped
    normalized = str(resolved).strip()
    if not normalized or normalized.upper() == "N/A":
        return None
    return normalized


def resolve_command_entries_with_meta(
    commands: Sequence[str],
    command_config: VerificationCommands,
) -> list[tuple[str, bool]]:
    """Expand stage command aliases into (resolved_cmd, is_e2e) tuples."""
    resolved: list[tuple[str, bool]] = []
    for raw_entry in commands:
        stripped = raw_entry.strip()
        if stripped == "extra_checks":
            for extra in command_config.extra_checks:
                normalized = str(extra).strip()
                if normalized and normalized.upper() != "N/A":
                    resolved.append((normalized, False))
            continue
        single = _resolve_command(raw_entry, command_config)
        if single is not None:
            resolved.append((single, stripped == "e2e_cmd"))
    return resolved


def resolve_command_entries(
    commands: Sequence[str],
    command_config: VerificationCommands,
) -> list[str]:
    """Expand stage command aliases (including extra_checks) into runnable shell strings."""
    return [cmd for cmd, _is_e2e in resolve_command_entries_with_meta(commands, command_config)]


def _build_env_with_local_bin() -> dict[str, str]:
    """Ensure ~/.local/bin is included in PATH so tools like compass are discoverable."""
    local_bin = str(Path.home() / ".local" / "bin")
    current_path = os.environ.get("PATH", "")
    path_parts = [part for part in current_path.split(os.pathsep) if part]
    if local_bin not in path_parts:
        path_parts.append(local_bin)
    return {"PATH": os.pathsep.join(path_parts)}


def _format_failure_summary(results: Sequence[CommandCheckResult]) -> str | None:
    """Build a concise feedback summary from failed CommandCheckResult entries."""
    failed = [item for item in results if not item.passed]
    if not failed:
        return None

    blocks: list[str] = []
    for item in failed:
        out = item.stdout.strip()
        err = item.stderr.strip()
        if out and err:
            detail = f"stderr:\n{err}\n\nstdout:\n{out}"
        else:
            detail = err or out or "(no output)"
        if len(detail) > 2000:
            detail = f"...{detail[-2000:]}"
        blocks.append(f"Command `{item.command}` failed (exit_code={item.exit_code}):\n{detail}")
    return "\n\n".join(blocks)


class SubprocessChecker:
    """DeterministicCheckerPort implementation executing commands via sh -c."""

    def run_commands(
        self,
        workspace_dir: Path,
        commands: Sequence[str],
        command_config: VerificationCommands,
        timeout_sec: int,
        extra_env: dict[str, str] | None = None,
    ) -> StageCheckReport:
        """Execute resolved verification commands inside workspace_dir."""
        env_overrides = _build_env_with_local_bin()
        if extra_env:
            base_path = env_overrides["PATH"]
            env_overrides.update(extra_env)
            if "PATH" not in extra_env:
                env_overrides["PATH"] = base_path
        results: list[CommandCheckResult] = []

        for resolved_cmd, is_e2e in resolve_command_entries_with_meta(commands, command_config):
            if is_e2e and any(not item.passed for item in results):
                continue

            outcome = execute_subprocess(
                cmd=["sh", "-c", resolved_cmd],
                cwd=workspace_dir,
                timeout_sec=timeout_sec,
                env_overrides=env_overrides,
            )
            stderr = outcome.stderr
            if outcome.error and outcome.error not in stderr:
                stderr = f"{stderr}\n{outcome.error}".strip()
            passed = not outcome.timed_out and not outcome.not_found and outcome.exit_code == 0
            results.append(
                CommandCheckResult(
                    command=resolved_cmd,
                    exit_code=outcome.exit_code,
                    stdout=outcome.stdout,
                    stderr=stderr,
                    duration_sec=outcome.duration_sec,
                    passed=passed,
                )
            )

        tuple_results = tuple(results)
        failure_summary = _format_failure_summary(tuple_results)
        return StageCheckReport(
            passed=failure_summary is None,
            results=tuple_results,
            failure_summary=failure_summary,
        )
