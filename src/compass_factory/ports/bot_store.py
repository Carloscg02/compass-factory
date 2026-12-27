"""Port for the bots a person connects, what each may do and what they have asked for."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from compass_factory.core.bots import Bot, BotCall, Grant, Proposal, ProposalStatus


class BotStorePort(Protocol):
    def initialize(self) -> None: ...

    def create_bot(self, name: str, key_hash: str, grants: Sequence[Grant]) -> Bot:
        """Raises ValueError when an active bot already has that name."""
        ...

    def list_bots(self) -> list[Bot]:
        """Active ones only."""
        ...

    def get_bot(self, bot_id: str) -> Bot | None: ...

    def bot_by_key(self, key_hash: str) -> Bot | None:
        """The active bot of a key, noting that it was used."""
        ...

    def update_bot(
        self, bot_id: str, *, name: str | None, grants: Sequence[Grant] | None
    ) -> Bot | None: ...

    def revoke_bot(self, bot_id: str) -> bool: ...

    def add_proposal(self, proposal: Proposal, *, limit: int, since: str) -> tuple[str, str] | None:
        """Save it unless its title is taken: then what has it, as (kind, id).

        Raises DailyLimitReached. All in one step, so that two at once cannot pass a limit.
        """
        ...

    def get_proposal(self, proposal_id: str) -> Proposal | None: ...

    def list_proposals(self, status: ProposalStatus) -> list[Proposal]: ...

    def settle_proposal(
        self, proposal_id: str, status: ProposalStatus, item_id: str | None = None
    ) -> bool:
        """Only a pending one. False when somebody settled it first."""
        ...

    def drop_proposal(self, proposal_id: str) -> None:
        """Forget a pending one, as if it had never been made."""
        ...

    def reserve_launch(
        self, bot_id: str, repo: str, item_id: str, *, limit: int, since: str
    ) -> int:
        """Raises DailyLimitReached."""
        ...

    def release_launch(self, launch_id: int) -> None: ...

    def used_since(self, bot_id: str, repo: str, since: str) -> tuple[int, int]:
        """Proposals and launches."""
        ...

    def note_call(self, bot_id: str, tool: str, repo: str | None, outcome: str) -> None: ...

    def recent_calls(self, bot_id: str, limit: int = 10) -> list[BotCall]: ...
