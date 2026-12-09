"""Port protocol and models for per-task incremental live log streaming."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class LiveLogSecurityError(ValueError):
    """Raised when a task ID violates confinement rules for live logs."""


@dataclass(frozen=True, slots=True)
class LiveLogEntry:
    """Single sequenced output line captured for a running task."""

    seq: int
    ts: str
    task_id: str
    stage_id: str
    stream: str
    text: str


class LiveLogSinkPort(Protocol):
    """Contract for bounded append-only per-task live output logs."""

    def append_line(
        self,
        task_id: str,
        *,
        stage_id: str,
        stream: str,
        text: str,
    ) -> LiveLogEntry | None:
        """Append a live output line for task_id, returning the entry or None if capped."""
        ...

    def read_lines(
        self,
        task_id: str,
        *,
        since_seq: int = 0,
        limit: int = 500,
    ) -> tuple[LiveLogEntry, ...]:
        """Read sequenced live log entries strictly after since_seq."""
        ...

    def read_lines_incremental(
        self,
        task_id: str,
        *,
        byte_offset: int = 0,
        since_seq: int = 0,
        limit: int = 500,
    ) -> tuple[tuple[LiveLogEntry, ...], int]:
        """Read live log entries starting at byte_offset, returning (entries, next_offset)."""
        ...

    def clear_task_log(self, task_id: str) -> None:
        """Delete the live log file for task_id if present."""
        ...
