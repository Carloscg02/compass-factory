"""Port protocol and transport error for Telegram Bot API clients."""

from __future__ import annotations

from typing import Protocol

from compass_factory.core.models import TelegramInlineButton, TelegramUpdate


class TelegramApiError(RuntimeError):
    """Raised when a Telegram Bot API request fails or returns an invalid payload."""


class TelegramClientPort(Protocol):
    """Contract for outbound long-polling and messaging against Telegram Bot API."""

    def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout_sec: int = 20,
    ) -> list[TelegramUpdate]:
        """Poll incoming message and callback_query updates."""
        ...

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        inline_keyboard: tuple[tuple[TelegramInlineButton, ...], ...] = (),
    ) -> int:
        """Send a text message with optional inline keyboard buttons, returning message_id."""
        ...

    def answer_callback_query(
        self,
        callback_query_id: str,
        text: str | None = None,
    ) -> None:
        """Acknowledge an inline button callback_query."""
        ...
