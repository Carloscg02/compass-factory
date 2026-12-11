"""Factory helpers to construct configured RunnerRegistry instances."""

from __future__ import annotations

from compass_factory.adapters.agy_runner import AgyCliRunner
from compass_factory.adapters.claude_runner import ClaudeCliRunner
from compass_factory.adapters.codex_runner import CodexCliRunner
from compass_factory.adapters.docker_runner import DockerAgentRunner
from compass_factory.adapters.opencode_runner import OpenCodeCliRunner
from compass_factory.adapters.runner_common import CliAgentRunnerProtocol
from compass_factory.core.models import DockerRunnerConfig
from compass_factory.core.registry import RunnerRegistry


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
        AgyCliRunner(binary=agy_binary),
        ClaudeCliRunner(binary=claude_binary),
        CodexCliRunner(binary=codex_binary),
        OpenCodeCliRunner(binary=opencode_binary),
    ]
    for runner in runners:
        if docker_config is not None and docker_config.enabled:
            registry.register(
                runner.name,
                DockerAgentRunner(
                    inner=runner,
                    config=docker_config,
                    docker_binary=docker_binary,
                ),
            )
        else:
            registry.register(runner.name, runner)
    return registry
