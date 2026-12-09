"""Port interface and error hierarchy for persistent verification artifact storage."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from compass_factory.core.models import EvidenceArtifact


class ArtifactStoreError(RuntimeError):
    """Base error raised by ArtifactStorePort implementations."""


class ArtifactSecurityError(ArtifactStoreError):
    """Raised when a task ID or artifact path violates confinement rules."""


class ArtifactNotFoundError(ArtifactStoreError):
    """Raised when a requested persisted artifact does not exist."""


class ArtifactStorePort(Protocol):
    """Port for persisting, resolving, and pruning task verification artifacts."""

    def prepare_staging_dir(self, task_id: str) -> Path:
        """Create and return an isolated staging directory outside the Git worktree."""

    def cleanup_staging_dir(self, task_id: str) -> None:
        """Remove the temporary staging directory for a task if it exists."""

    def collect_media_artifacts(
        self,
        task_id: str,
        source_dirs: Sequence[Path],
        *,
        clear_existing_media: bool = True,
    ) -> tuple[EvidenceArtifact, ...]:
        """Collect allowed screenshots/videos from staging/scan dirs with quotas."""

    def save_diff_snapshot(self, task_id: str, diff_text: str) -> EvidenceArtifact | None:
        """Persist a bounded unified diff snapshot (`diff.patch`) for a task."""

    def list_artifacts(self, task_id: str) -> tuple[EvidenceArtifact, ...]:
        """List all persisted verification artifacts for a task in deterministic order."""

    def resolve_artifact_path(self, task_id: str, relative_path: str) -> Path:
        """Validate and resolve a persisted artifact path strictly within the task root."""

    def delete_media_artifacts(self, task_id: str) -> tuple[int, int]:
        """Delete media files for a task while preserving diff.patch.

        Returns `(files_deleted, bytes_freed)`.
        """

    def delete_task_artifacts(self, task_id: str) -> tuple[bool, int]:
        """Delete the entire artifact directory for a task.

        Returns `(deleted, bytes_freed)`.
        """

    def measure_task_artifacts_bytes(self, task_id: str) -> int:
        """Return total size in bytes of persisted artifacts for a task."""

    def list_task_ids(self) -> tuple[str, ...]:
        """Return sorted task IDs that currently have persisted artifact directories."""
