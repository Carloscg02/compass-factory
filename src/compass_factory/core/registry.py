"""Provider-agnostic registry mapping abstract pipeline roles to agent runners."""

from __future__ import annotations

from compass_factory.core.models import RoleRoutingConfig
from compass_factory.ports.agent_runner import AgentRunnerPort


class UnknownRoleError(KeyError):
    """Raised when a requested pipeline role is missing from role routing configuration."""


class UnknownRunnerError(KeyError):
    """Raised when a configured runner name is not registered in RunnerRegistry."""


class RunnerRegistry:
    """In-memory registry resolving abstract roles to registered AgentRunnerPort adapters."""

    def __init__(self) -> None:
        self._runners: dict[str, AgentRunnerPort] = {}

    def register(self, name: str, runner: AgentRunnerPort) -> None:
        """Register an AgentRunnerPort implementation under a normalized name."""
        key = name.strip()
        if not key:
            raise ValueError("Runner name must not be empty.")
        self._runners[key] = runner

    def get(self, name: str) -> AgentRunnerPort:
        """Fetch a registered runner by name or raise UnknownRunnerError."""
        runner = self._runners.get(name)
        if runner is None:
            raise UnknownRunnerError(f"Runner '{name}' is not registered.")
        return runner

    def list_runners(self) -> tuple[str, ...]:
        """Return sorted tuple of registered runner names."""
        return tuple(sorted(self._runners))

    def resolve_for_role(
        self,
        role: str,
        roles_config: dict[str, RoleRoutingConfig],
    ) -> tuple[AgentRunnerPort, str]:
        """Resolve an abstract role into its configured (AgentRunnerPort, model) pair."""
        routing = roles_config.get(role)
        if routing is None:
            raise UnknownRoleError(f"Role '{role}' is not configured in roles routing.")
        runner = self.get(routing.runner)
        return runner, routing.model
