"""Port protocol for remote Git push and Pull Request delivery."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from compass_factory.core.models import (
    DeliveryConfig,
    MergeAuthorization,
    PrDeliveryResult,
)


class PrDeliveryError(RuntimeError):
    """Raised when pushing a branch or creating/updating/merging a PR fails."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.status_code = status_code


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
        merge_authorization: MergeAuthorization | None = None,
        require_explicit_merge_authorization: bool = False,
        expected_repo_remote: str | None = None,
    ) -> PrDeliveryResult:
        """Push the task branch and create, promote, or merge its Pull Request."""
        ...
