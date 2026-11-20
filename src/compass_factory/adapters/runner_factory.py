"""Factory helpers to construct configured RunnerRegistry instances."""

from __future__ import annotations

from compass_factory.adapters.agy_runner import AgyCliRunner
from compass_factory.adapters.opencode_runner import OpenCodeCliRunner
from compass_factory.core.registry import RunnerRegistry


def build_default_runner_registry(
    agy_binary: str = "agy",
    opencode_binary: str = "opencode",
) -> RunnerRegistry:
    """Create a RunnerRegistry pre-populated with default CLI agent runners."""
    registry = RunnerRegistry()
    registry.register("agy", AgyCliRunner(binary=agy_binary))
    registry.register("opencode", OpenCodeCliRunner(binary=opencode_binary))
    return registry
