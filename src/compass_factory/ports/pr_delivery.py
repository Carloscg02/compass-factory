"""Port protocol for remote Git push and Pull Request delivery."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from compass_factory.core.models import DeliveryConfig, PrDeliveryResult


class PrDeliveryError(RuntimeError):
    """Raised when pushing a branch or creating/updating/merging a PR fails."""


class PrDeliveryPort(Protocol):
    """Contract for pushing task branches and managing remote Pull Requests."""

    def deliver_pr(
        self,
        *,
        worktree_path: Path,
        branch_name: str,
        title: str,
        body: str,
        delivery_config: DeliveryConfig,
        draft: bool,
        auto_merge: bool,
        existing_pr_url: str | None = None,
    ) -> PrDeliveryResult:
        """Push the task branch and create, promote, or merge its Pull Request."""
        ...
