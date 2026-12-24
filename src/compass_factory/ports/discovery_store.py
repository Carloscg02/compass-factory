"""Port protocol for persistent pre-spec Discovery session tracking."""

from __future__ import annotations

from typing import Protocol

from compass_factory.core.call_budget import CallLedger
from compass_factory.core.models import (
    BacklogSplitProposal,
    DiscoverySessionRecord,
    DiscoveryStatus,
)


class DiscoveryStorePort(CallLedger, Protocol):
    """Contract for transactional pre-spec Discovery session persistence."""

    def create_discovery_session(
        self,
        session_id: str,
        chat_id: int,
        repo_alias: str,
        repo_path: str,
        initial_idea: str,
        *,
        backlog_item_id: str | None = None,
    ) -> DiscoverySessionRecord:
        """Insert a new Discovery session in ACTIVE status."""
        ...

    def get_discovery_session(self, session_id: str) -> DiscoverySessionRecord | None:
        """Fetch a Discovery session by id or return None."""
        ...

    def get_active_discovery_session(self, chat_id: int) -> DiscoverySessionRecord | None:
        """Fetch the active Discovery session for a chat_id or return None."""
        ...

    def list_discovery_sessions(
        self,
        status: DiscoveryStatus | None = None,
        limit: int = 50,
    ) -> list[DiscoverySessionRecord]:
        """List Discovery sessions ordered by most recently updated, optionally filtered."""
        ...

    def append_discovery_turn(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        latest_brief: str | None = None,
        latest_split: tuple[BacklogSplitProposal, ...] | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> DiscoverySessionRecord:
        """Append a turn to an ACTIVE Discovery session and accumulate metrics."""
        ...

    def set_discovery_backlog_item(
        self,
        session_id: str,
        backlog_item_id: str | None,
    ) -> DiscoverySessionRecord:
        """Link or unlink a Discovery session with a backlog item id."""
        ...

    def complete_discovery_session(
        self,
        session_id: str,
        status: DiscoveryStatus,
        *,
        created_task_id: str | None = None,
    ) -> DiscoverySessionRecord:
        """Transition an ACTIVE Discovery session to CONFIRMED or DISCARDED."""
        ...

    def prune_discovery_sessions(
        self,
        *,
        older_than_days: int = 30,
        now_iso: str | None = None,
    ) -> int:
        """Delete closed Discovery sessions older than older_than_days, preserving ACTIVE."""
        ...
