"""Port protocol for deterministic shell verification checks."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from compass_factory.core.models import StageCheckReport, VerificationCommands


class DeterministicCheckerPort(Protocol):
    """Contract for running deterministic test, lint, and compass check commands."""

    def run_commands(
        self,
        workspace_dir: Path,
        commands: Sequence[str],
        command_config: VerificationCommands,
        timeout_sec: int,
        extra_env: dict[str, str] | None = None,
    ) -> StageCheckReport:
        """Resolve and execute stage verification commands inside workspace_dir."""
        ...
