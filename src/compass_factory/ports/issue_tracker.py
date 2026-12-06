"""Port protocol for polling and updating remote issue trackers."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol, runtime_checkable

from compass_factory.core.models import GitHubIssue


class IssueTrackerError(RuntimeError):
    """Raised when an issue tracker operation fails."""


@runtime_checkable
class IssueTrackerPort(Protocol):
    """Contract for listing open issues and updating labels/comments."""

    def list_open_issues(
        self,
        repo_path: Path,
        *,
        label: str,
        limit: int = 50,
    ) -> list[GitHubIssue]:
        """List open issues matching the given trigger label."""
        ...

    def update_labels(
        self,
        repo_path: Path,
        issue_number: int,
        *,
        add_labels: Sequence[str] = (),
        remove_labels: Sequence[str] = (),
    ) -> None:
        """Add and/or remove labels on an issue."""
        ...

    def add_comment(
        self,
        repo_path: Path,
        issue_number: int,
        body: str,
    ) -> None:
        """Post a comment on an issue."""
        ...
