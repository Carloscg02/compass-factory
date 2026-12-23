"""DeterministicCheckerPort adapter running verification commands in isolated containers."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from pathlib import Path

from compass_factory.adapters.docker_runner import (
    UnsafeWorkspaceError,
    build_hardened_container_prefix,
    collect_container_env,
    is_forbidden_mount_path,
    resolve_host_docker_env,
)
from compass_factory.adapters.runner_common import execute_subprocess
from compass_factory.adapters.subprocess_checker import (
    SubprocessChecker,
    _format_failure_summary,
    resolve_command_entries_with_meta,
)
from compass_factory.core.models import (
    CommandCheckResult,
    StageCheckReport,
    VerificationCommands,
    VerifyDockerConfig,
)
from compass_factory.ports.deterministic_checker import DeterministicCheckerPort


class DockerChecker:
    """Strategy/Decorator DeterministicCheckerPort executing checks in ephemeral containers."""

    def __init__(
        self,
        default_config: VerifyDockerConfig | None = None,
        fallback: DeterministicCheckerPort | None = None,
    ) -> None:
        self._default_config = (
            default_config if default_config is not None else VerifyDockerConfig()
        )
        self._fallback: DeterministicCheckerPort = (
            fallback if fallback is not None else SubprocessChecker()
        )

    def build_docker_command(
        self,
        workspace_dir: Path,
        resolved_cmd: str,
        container_name: str,
        config: VerifyDockerConfig,
        extra_env: dict[str, str] | None = None,
    ) -> list[str]:
        """Build hardened `docker run` CLI command for a single verification command."""
        cmd = build_hardened_container_prefix(
            binary=config.binary,
            config=config,
            container_name=container_name,
            workspace_dir=workspace_dir,
            workspace_mode="rw",
            git_common_mode="ro",
            shm_size=config.shm_size,
        )

        env_map = collect_container_env(
            config.env_passthrough,
            extra_env,
            excluded_keys=frozenset({"COMPASS_ARTIFACTS_DIR"}),
        )

        if extra_env:
            raw_artifacts = next(
                (v for k, v in extra_env.items() if k.strip() == "COMPASS_ARTIFACTS_DIR"),
                None,
            )
            if raw_artifacts is not None and raw_artifacts.strip():
                candidate = Path(raw_artifacts.strip())
                host_artifacts = (
                    str(candidate)
                    if candidate.is_absolute()
                    else str((workspace_dir / candidate).resolve())
                )
                if not is_forbidden_mount_path(host_artifacts) and not is_forbidden_mount_path(
                    config.artifacts_container_dir, check_host_fs=False
                ):
                    cmd.extend(
                        ["-v", f"{host_artifacts}:{config.artifacts_container_dir}:rw"]
                    )
                    env_map["COMPASS_ARTIFACTS_DIR"] = config.artifacts_container_dir

        for key, value in env_map.items():
            cmd.extend(["-e", f"{key}={value}"])

        cmd.extend([config.image, "sh", "-c", resolved_cmd])
        return cmd

    def _cleanup_container(
        self,
        *,
        binary: str,
        container_name: str,
        cwd: Path,
        timeout_sec: int,
        host_env: dict[str, str] | None,
    ) -> None:
        """Best-effort forced container removal after a command timeout."""
        try:
            execute_subprocess(
                cmd=[binary, "rm", "-f", container_name],
                cwd=cwd,
                timeout_sec=timeout_sec,
                env_overrides=host_env,
            )
        except Exception:
            pass

    def run_commands(
        self,
        workspace_dir: Path,
        commands: Sequence[str],
        command_config: VerificationCommands,
        timeout_sec: int,
        extra_env: dict[str, str] | None = None,
        verify_docker: VerifyDockerConfig | None = None,
    ) -> StageCheckReport:
        """Execute verification commands in Docker when enabled, else delegate to fallback."""
        effective_cfg = verify_docker if verify_docker is not None else self._default_config
        if not effective_cfg.enabled:
            return self._fallback.run_commands(
                workspace_dir=workspace_dir,
                commands=commands,
                command_config=command_config,
                timeout_sec=timeout_sec,
                extra_env=extra_env,
            )

        host_env = resolve_host_docker_env(effective_cfg.docker_host)
        results: list[CommandCheckResult] = []
        for resolved_cmd, is_e2e in resolve_command_entries_with_meta(commands, command_config):
            if is_e2e and any(not item.passed for item in results):
                continue

            container_name = f"compass-verify-{uuid.uuid4().hex[:12]}"
            try:
                cmd = self.build_docker_command(
                    workspace_dir=workspace_dir,
                    resolved_cmd=resolved_cmd,
                    container_name=container_name,
                    config=effective_cfg,
                    extra_env=extra_env,
                )
            except UnsafeWorkspaceError as exc:
                results.append(
                    CommandCheckResult(
                        command=resolved_cmd,
                        exit_code=125,
                        stdout="",
                        stderr=str(exc),
                        duration_sec=0.0,
                        passed=False,
                    )
                )
                break
            outcome = execute_subprocess(
                cmd=cmd,
                cwd=workspace_dir,
                timeout_sec=timeout_sec,
                env_overrides=host_env,
            )
            if outcome.timed_out:
                self._cleanup_container(
                    binary=effective_cfg.binary,
                    container_name=container_name,
                    cwd=workspace_dir,
                    timeout_sec=effective_cfg.cleanup_timeout_sec,
                    host_env=host_env,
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
