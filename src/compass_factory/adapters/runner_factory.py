"""Factory helpers to construct configured RunnerRegistry instances."""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from pathlib import Path

from compass_factory.adapters.agy_runner import AgyCliRunner
from compass_factory.adapters.claude_runner import ClaudeCliRunner
from compass_factory.adapters.codex_runner import CodexCliRunner
from compass_factory.adapters.docker_runner import (
    DockerAgentRunner,
    UnsafeWorkspaceError,
    build_hardened_container_prefix,
)
from compass_factory.adapters.opencode_runner import OpenCodeCliRunner
from compass_factory.adapters.runner_common import CliAgentRunnerProtocol, execute_subprocess
from compass_factory.core.models import DockerRunnerConfig
from compass_factory.core.registry import RunnerRegistry
from compass_factory.ports.agent_runner import AgentAvailability

_PREFLIGHT_TIMEOUT_SEC = 10


def _resolve_bare_binary(binary: str, cwd: Path) -> str | None:
    """Resolve a command name on PATH without executing it."""
    path_parts = [
        part for part in os.environ.get("PATH", "").split(os.pathsep) if part
    ]
    for candidate in (
        str(cwd / ".venv" / "bin"),
        str(Path.home() / ".local" / "bin"),
        str(Path.home() / ".opencode" / "bin"),
    ):
        if candidate not in path_parts:
            path_parts.append(candidate)
    return shutil.which(binary, path=os.pathsep.join(path_parts))


def _probe_binary(binary: str, workspace_dir: Path) -> AgentAvailability:
    """Probe that a CLI binary can actually be launched without spending model calls."""
    cwd = workspace_dir if workspace_dir.is_dir() else Path.cwd()
    executable = binary
    if os.sep not in binary and (os.altsep is None or os.altsep not in binary):
        resolved = _resolve_bare_binary(binary, cwd)
        if resolved is None:
            return AgentAvailability(
                available=False,
                reason=f"no se encontró el ejecutable '{binary}'",
            )
        executable = resolved
    try:
        outcome = execute_subprocess(
            cmd=[executable, "--version"],
            cwd=cwd,
            timeout_sec=_PREFLIGHT_TIMEOUT_SEC,
        )
    except Exception as exc:
        return AgentAvailability(
            available=False,
            reason=f"no se pudo ejecutar '{binary}': {exc}",
        )
    if outcome.not_found:
        return AgentAvailability(
            available=False,
            reason=f"no se encontró el ejecutable '{binary}'",
        )
    if outcome.timed_out:
        return AgentAvailability(
            available=False,
            reason=f"'{binary} --version' no respondió en {_PREFLIGHT_TIMEOUT_SEC}s",
        )
    if outcome.error:
        return AgentAvailability(
            available=False,
            reason=f"no se pudo ejecutar '{binary}': {outcome.error}",
        )
    if outcome.exit_code != 0:
        detail = (outcome.stderr or outcome.stdout or "").strip().splitlines()
        suffix = f": {detail[0]}" if detail else ""
        return AgentAvailability(
            available=False,
            reason=f"'{binary} --version' salió con código {outcome.exit_code}{suffix}",
        )
    return AgentAvailability(available=True)


class _PreflightCliMixin:
    """Adds subprocess-based availability checks to CLI runners built by the factory."""

    name: str
    _binary: str

    def check_available(self, workspace_dir: Path) -> AgentAvailability:
        return _probe_binary(self._binary, workspace_dir)


class _PreflightAgyCliRunner(_PreflightCliMixin, AgyCliRunner):
    pass


class _PreflightClaudeCliRunner(_PreflightCliMixin, ClaudeCliRunner):
    pass


class _PreflightCodexCliRunner(_PreflightCliMixin, CodexCliRunner):
    pass


class _PreflightOpenCodeCliRunner(_PreflightCliMixin, OpenCodeCliRunner):
    pass


class _PreflightDockerAgentRunner(DockerAgentRunner):
    """Checks the configured Docker daemon and that the agent starts in its container."""

    def _probe_daemon(self, cwd: Path) -> AgentAvailability:
        try:
            outcome = execute_subprocess(
                cmd=[self._docker_binary, "info", "--format", "{{json .ServerVersion}}"],
                cwd=cwd,
                timeout_sec=_PREFLIGHT_TIMEOUT_SEC,
                env_overrides=self._host_docker_env(),
            )
        except Exception as exc:
            return AgentAvailability(
                available=False,
                reason=f"no se pudo consultar el daemon de Docker: {exc}",
            )
        if outcome.not_found:
            return AgentAvailability(
                available=False,
                reason=f"no se encontró el ejecutable '{self._docker_binary}'",
            )
        if outcome.timed_out:
            return AgentAvailability(
                available=False,
                reason=(
                    f"el daemon de Docker no respondió en {_PREFLIGHT_TIMEOUT_SEC}s "
                    f"('{self._docker_binary} info')"
                ),
            )
        if outcome.error:
            return AgentAvailability(
                available=False,
                reason=f"no se pudo consultar el daemon de Docker: {outcome.error}",
            )
        if outcome.exit_code != 0:
            detail = (outcome.stderr or outcome.stdout or "").strip().splitlines()
            suffix = f": {detail[0]}" if detail else ""
            return AgentAvailability(
                available=False,
                reason=(
                    f"el daemon de Docker no responde "
                    f"('{self._docker_binary} info' salió con código {outcome.exit_code}{suffix})"
                ),
            )
        return AgentAvailability(available=True)

    def _cleanup_preflight_container(self, container_name: str, cwd: Path) -> None:
        try:
            execute_subprocess(
                cmd=[self._docker_binary, "rm", "-f", container_name],
                cwd=cwd,
                timeout_sec=max(1, int(self._config.cleanup_timeout_sec)),
                env_overrides=self._host_docker_env(),
            )
        except Exception:
            pass

    def _probe_container_agent(self, cwd: Path) -> AgentAvailability:
        inner_binary = getattr(self._inner, "_binary", None)
        if not isinstance(inner_binary, str) or not inner_binary.strip():
            return AgentAvailability(
                available=False,
                reason=f"el agente '{self.name}' no expone un ejecutable para arrancar",
            )
        container_name = f"compass-preflight-{uuid.uuid4().hex[:12]}"
        with tempfile.TemporaryDirectory(prefix="compass-preflight-") as probe_dir:
            try:
                prefix = build_hardened_container_prefix(
                    binary=self._docker_binary,
                    config=self._config,
                    container_name=container_name,
                    workspace_dir=Path(probe_dir),
                    workspace_mode="ro",
                    git_common_mode="ro",
                    runner=self.name,
                )
            except (UnsafeWorkspaceError, OSError, ValueError) as exc:
                return AgentAvailability(
                    available=False,
                    reason=f"no se pudo preparar el contenedor de '{self.name}': {exc}",
                )
            cmd = [*prefix, self._config.image, inner_binary, "--help"]
            try:
                outcome = execute_subprocess(
                    cmd=cmd,
                    cwd=cwd,
                    timeout_sec=_PREFLIGHT_TIMEOUT_SEC,
                    env_overrides=self._host_docker_env(),
                )
            except Exception as exc:
                return AgentAvailability(
                    available=False,
                    reason=(
                        f"no se pudo arrancar el ejecutable '{inner_binary}' "
                        f"en el contenedor de '{self.name}': {exc}"
                    ),
                )
            if outcome.timed_out:
                self._cleanup_preflight_container(container_name, cwd)
                return AgentAvailability(
                    available=False,
                    reason=(
                        f"el ejecutable '{inner_binary}' no respondió en el contenedor "
                        f"de '{self.name}' en {_PREFLIGHT_TIMEOUT_SEC}s"
                    ),
                )
            if outcome.not_found:
                return AgentAvailability(
                    available=False,
                    reason=f"no se encontró el ejecutable '{self._docker_binary}'",
                )
            if outcome.error:
                return AgentAvailability(
                    available=False,
                    reason=(
                        f"no se pudo arrancar '{inner_binary}' en el contenedor "
                        f"de '{self.name}': {outcome.error}"
                    ),
                )
            if outcome.exit_code != 0:
                detail = (outcome.stderr or outcome.stdout or "").strip().splitlines()
                suffix = f": {detail[0]}" if detail else ""
                return AgentAvailability(
                    available=False,
                    reason=(
                        f"el ejecutable '{inner_binary}' no arrancó en el contenedor "
                        f"de '{self.name}' (código {outcome.exit_code}{suffix})"
                    ),
                )
            return AgentAvailability(available=True)

    def check_available(self, workspace_dir: Path) -> AgentAvailability:
        cwd = workspace_dir if workspace_dir.is_dir() else Path.cwd()
        daemon = self._probe_daemon(cwd)
        if not daemon.available:
            return daemon
        return self._probe_container_agent(cwd)


def build_default_runner_registry(
    agy_binary: str = "agy",
    opencode_binary: str = "opencode",
    claude_binary: str = "claude",
    codex_binary: str = "codex",
    docker_config: DockerRunnerConfig | None = None,
    docker_binary: str | None = None,
) -> RunnerRegistry:
    """Create a RunnerRegistry pre-populated with default CLI agent runners."""
    registry = RunnerRegistry()
    runners: list[CliAgentRunnerProtocol] = [
        _PreflightAgyCliRunner(binary=agy_binary),
        _PreflightClaudeCliRunner(binary=claude_binary),
        _PreflightCodexCliRunner(binary=codex_binary),
        _PreflightOpenCodeCliRunner(binary=opencode_binary),
    ]
    for runner in runners:
        if docker_config is not None and docker_config.enabled:
            registry.register(
                runner.name,
                _PreflightDockerAgentRunner(
                    inner=runner,
                    config=docker_config,
                    docker_binary=docker_binary,
                ),
            )
        else:
            registry.register(runner.name, runner)
    return registry
