"""Port protocol for persistent integrated backlog management."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from compass_factory.core.backlog_link import BacklogLinkRepair
from compass_factory.core.models import (
    UNSET,
    BacklogImportItemResult,
    BacklogItemKind,
    BacklogItemRecord,
    BacklogItemStatus,
    BacklogPriority,
    DiscoverySessionRecord,
    TaskRecord,
    _UnsetType,
)


class BacklogItemNotFoundError(LookupError):
    """Raised when referencing a backlog item_id that does not exist in the store."""


class BacklogItemChangedError(Exception):
    """Raised when the text of an item is not the one its new version was written from."""


class BacklogStorePort(Protocol):
    """Contract for transactional CRUD persistence of backlog phases and features."""

    def save_discovery_backlog(
        self,
        session: DiscoverySessionRecord,
        *,
        existing: BacklogItemRecord | None,
        new_item_id: str,
        title: str,
        summary: str,
        details_md: str,
        kind: BacklogItemKind,
        parent_id: str | None,
        priority: BacklogPriority,
    ) -> tuple[BacklogItemRecord, DiscoverySessionRecord]:
        """Save an active session and its backlog link atomically."""
        ...

    def split_backlog_item(
        self,
        origin: BacklogItemRecord,
        parts: Sequence[BacklogItemRecord],
        *,
        session: DiscoverySessionRecord,
    ) -> tuple[BacklogItemRecord, tuple[BacklogItemRecord, ...]]:
        """Create every part of an order in one step. Repeating it returns the same parts.

        A part that exists with another text rejects the whole split. So does an origin or a
        conversation that is no longer the one that was divided.
        """
        ...

    def create_backlog_item(
        self,
        item_id: str,
        repo_alias: str,
        repo_path: str,
        title: str,
        *,
        parent_id: str | None = None,
        kind: BacklogItemKind = BacklogItemKind.FEATURE,
        summary: str = "",
        details_md: str = "",
        priority: BacklogPriority = BacklogPriority.P2,
        status: BacklogItemStatus = BacklogItemStatus.OPEN,
        position: int = 0,
        discovery_session_id: str | None = None,
        task_id: str | None = None,
        source_key: str | None = None,
        import_base_title: str | None = None,
        import_base_details_md: str | None = None,
        import_base_priority: BacklogPriority | None = None,
    ) -> BacklogItemRecord:
        """Insert a new backlog item."""
        ...

    def get_backlog_item(self, item_id: str) -> BacklogItemRecord:
        """Fetch a backlog item by id or raise BacklogItemNotFoundError."""
        ...

    def list_backlog_items(
        self,
        *,
        repo_alias: str | None = None,
        status: BacklogItemStatus | None = None,
        kind: BacklogItemKind | None = None,
        parent_id: str | None = None,
        include_archived: bool = False,
        order_by_updated: bool = False,
    ) -> list[BacklogItemRecord]:
        """List backlog items ordered by position/priority or most recently updated."""
        ...

    def update_backlog_item(
        self,
        item_id: str,
        *,
        parent_id: str | None | _UnsetType = UNSET,
        kind: BacklogItemKind | _UnsetType = UNSET,
        title: str | _UnsetType = UNSET,
        summary: str | _UnsetType = UNSET,
        details_md: str | _UnsetType = UNSET,
        priority: BacklogPriority | _UnsetType = UNSET,
        status: BacklogItemStatus | _UnsetType = UNSET,
        position: int | _UnsetType = UNSET,
        discovery_session_id: str | None | _UnsetType = UNSET,
        task_id: str | None | _UnsetType = UNSET,
        source_key: str | None | _UnsetType = UNSET,
    ) -> BacklogItemRecord:
        """Update fields of an existing backlog item."""
        ...

    def revise_backlog_item(
        self,
        item_id: str,
        expected_rev: str,
        *,
        title: str,
        summary: str,
        details_md: str,
        priority: BacklogPriority,
    ) -> BacklogItemRecord:
        """Replace the text of an item, only if it still is the one with ``expected_rev``.

        Saving again the text it already has is not a conflict.
        """
        ...

    def delete_backlog_item(self, item_id: str) -> int:
        """Delete a backlog item (cascading children if phase) and return deleted count."""
        ...

    def find_backlog_item_by_source_key(
        self,
        repo_alias: str,
        source_key: str,
    ) -> BacklogItemRecord | None:
        """Fetch a backlog item by (repo_alias, source_key) or return None."""
        ...

    def update_backlog_item_from_import(
        self,
        item_id: str,
        *,
        expected_repo_path: str,
        repo_alias: str | _UnsetType = UNSET,
        title: str | _UnsetType = UNSET,
        details_md: str | _UnsetType = UNSET,
        priority: BacklogPriority | _UnsetType = UNSET,
        parent_id: str | None | _UnsetType = UNSET,
        status: BacklogItemStatus | _UnsetType = UNSET,
    ) -> BacklogImportItemResult:
        """Atomically reconcile an imported backlog item inside one write transaction.

        Checks repository path identity, field-level three-way comparison against the
        last imported base (preserving local edits and reporting conflicts), and
        active-work/completed-task status guards on the latest stored row inside the
        same write transaction before persisting changes.
        """
        ...

    def repair_backlog_link(self, item_id: str, *, apply: bool = False) -> BacklogLinkRepair:
        """Check historical Discovery evidence and optionally restore an unambiguous link."""
        ...

    def find_backlog_item_for_task(self, task: TaskRecord) -> str | None:
        """Find the unique item explicitly linked to this task in its repository."""
        ...
