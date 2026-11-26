"""Notification adapters implementing NotifierPort."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from compass_factory.core.models import NotificationEvent


class NullNotifier:
    """Default no-op notifier when no external notification sink is configured."""

    def notify(self, event: NotificationEvent) -> None:
        """Ignore the notification event."""
        _ = event


class JsonlFileNotifier:
    """Append-only JSON Lines notifier writing NotificationEvent records to disk."""

    def __init__(self, file_path: Path) -> None:
        self._file_path = file_path

    def notify(self, event: NotificationEvent) -> None:
        """Serialize and append a NotificationEvent as a single JSON line."""
        self._file_path.parent.mkdir(parents=True, exist_ok=True)
        payload = asdict(event)
        payload["status"] = event.status.value
        with self._file_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
