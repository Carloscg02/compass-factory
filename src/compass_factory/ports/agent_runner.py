"""Port protocol for headless CLI or API agent runners."""

from __future__ import annotations

from typing import Protocol

from compass_factory.core.models import RunRequest, RunResult


class AgentRunnerPort(Protocol):
    """Contract for executing a single headless turn in a workspace."""

    name: str

    def run(self, request: RunRequest) -> RunResult:
        """Execute the agent turn and return a normalized RunResult."""
        ...
