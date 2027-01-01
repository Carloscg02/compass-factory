"""Port protocol for headless CLI or API agent runners."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from compass_factory.core.models import RunRequest, RunResult


@dataclass(frozen=True, slots=True)
class AgentAvailability:
    """Outcome of probing whether an agent runner can be started."""

    available: bool
    reason: str | None = None


@runtime_checkable
class AgentPreflightPort(Protocol):
    """Optional contract for runners that can verify they are ready to start."""

    def check_available(self, workspace_dir: Path) -> AgentAvailability:
        """Return whether the runner can start in the given workspace."""
        ...


class AgentRunnerPort(Protocol):
    """Contract for executing a single headless turn in a workspace."""

    name: str

    def run(self, request: RunRequest) -> RunResult:
        """Execute the agent turn and return a normalized RunResult."""
        ...
