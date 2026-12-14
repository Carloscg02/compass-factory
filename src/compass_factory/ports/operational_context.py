"""Port protocol for installation-authorized read-only operational probes."""

from __future__ import annotations

from typing import Protocol

from compass_factory.core.models import OperationalProbeConfig, OperationalProbeResult


class OperationalProbePort(Protocol):
    """Contract for running read-only probes declared in global installation config."""

    def run_probe(
        self,
        probe: OperationalProbeConfig,
        *,
        max_timeout_sec: int | None = None,
    ) -> OperationalProbeResult:
        """Execute a single authorized read-only probe in an isolated neutral context."""
        ...
