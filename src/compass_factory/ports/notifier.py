"""Port protocol for decoupled lifecycle event notifications."""

from __future__ import annotations

from typing import Protocol

from compass_factory.core.models import NotificationEvent


class NotifierPort(Protocol):
    """Contract for delivering task lifecycle notifications."""

    def notify(self, event: NotificationEvent) -> None:
        """Emit a lifecycle notification event."""
        ...
