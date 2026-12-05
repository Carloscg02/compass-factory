"""Port protocol for loading pluggable declarative workflow profiles."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from compass_factory.core.models import WorkflowProfile


class WorkflowLoadError(ValueError):
    """Raised when a workflow profile cannot be found, parsed, or validated."""


class WorkflowLoaderPort(Protocol):
    """Contract for resolving declarative workflow profiles across precedence layers."""

    def load(
        self,
        name: str,
        *,
        repo_path: Path | None = None,
        workflows_dir: Path | None = None,
        global_workflows_dir: Path | None = None,
    ) -> WorkflowProfile:
        """Load and validate a workflow profile by name."""
        ...

    def list_workflows(
        self,
        *,
        repo_path: Path | None = None,
        workflows_dir: Path | None = None,
        global_workflows_dir: Path | None = None,
    ) -> tuple[WorkflowProfile, ...]:
        """List all discoverable workflow profiles in effective precedence order."""
        ...
