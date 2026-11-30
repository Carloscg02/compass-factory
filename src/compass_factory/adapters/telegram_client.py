"""Python stdlib urllib implementation of TelegramClientPort."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from compass_factory.core.models import TelegramInlineButton, TelegramUpdate
from compass_factory.ports.telegram import TelegramApiError


class UrllibTelegramClient:
    """Zero-dependency Telegram Bot API client backed by urllib.request."""

    def __init__(
        self,
        bot_token: str,
        *,
        api_base_url: str = "https://api.telegram.org",
        request_timeout_sec: float | None = None,
    ) -> None:
        cleaned = bot_token.strip()
        if not cleaned:
            raise ValueError("Telegram bot token must not be empty.")
        self._bot_token = cleaned
        self._base_url = api_base_url.rstrip("/")
        self._request_timeout_sec = request_timeout_sec

    def _sanitize(self, message: str) -> str:
        """Strip bot_token occurrences from any diagnostic or error string."""
        return message.replace(self._bot_token, "<redacted>")

    def _post_json(
        self,
        method: str,
        payload: dict[str, Any],
        *,
        timeout: float,
    ) -> Any:
        url = f"{self._base_url}/bot{self._bot_token}/{method}"
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            url=url,
            data=body_bytes,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw_text = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = f"HTTP {exc.code}"
            try:
                err_body = exc.read().decode("utf-8", errors="replace")
                parsed_err = json.loads(err_body)
                if isinstance(parsed_err, dict) and parsed_err.get("description"):
                    detail = f"{detail}: {parsed_err['description']}"
                elif err_body.strip():
                    detail = f"{detail}: {err_body.strip()}"
            except Exception:
                pass
            raise TelegramApiError(
                self._sanitize(f"Telegram API {method} failed ({detail}).")
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TelegramApiError(
                self._sanitize(f"Telegram API {method} transport error: {exc}")
            ) from exc

        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise TelegramApiError(
                self._sanitize(f"Telegram API {method} returned invalid JSON: {exc}")
            ) from exc

        if not isinstance(data, dict) or data.get("ok") is not True:
            desc = data.get("description") if isinstance(data, dict) else str(data)
            raise TelegramApiError(
                self._sanitize(f"Telegram API {method} returned error: {desc}")
            )
        return data.get("result")

    def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout_sec: int = 20,
    ) -> list[TelegramUpdate]:
        """Poll updates from Telegram Bot API getUpdates."""
        payload: dict[str, Any] = {
            "timeout": timeout_sec,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            payload["offset"] = offset
        effective_timeout = (
            self._request_timeout_sec
            if self._request_timeout_sec is not None
            else max(float(timeout_sec) + 10.0, 15.0)
        )
        result = self._post_json("getUpdates", payload, timeout=effective_timeout)
        if not isinstance(result, list):
            return []

        updates: list[TelegramUpdate] = []
        for item in result:
            if not isinstance(item, dict) or "update_id" not in item:
                continue
            update_id = int(item["update_id"])
            callback_query = item.get("callback_query")
            if isinstance(callback_query, dict):
                msg = callback_query.get("message")
                chat = msg.get("chat") if isinstance(msg, dict) else None
                if isinstance(chat, dict) and "id" in chat:
                    msg_id = (
                        int(msg["message_id"])
                        if isinstance(msg, dict) and msg.get("message_id") is not None
                        else None
                    )
                    cb_data = callback_query.get("data")
                    updates.append(
                        TelegramUpdate(
                            update_id=update_id,
                            chat_id=int(chat["id"]),
                            callback_query_id=str(callback_query.get("id", "")),
                            callback_data=str(cb_data) if cb_data is not None else None,
                            message_id=msg_id,
                        )
                    )
                continue

            message = item.get("message")
            if isinstance(message, dict):
                chat = message.get("chat")
                if isinstance(chat, dict) and "id" in chat:
                    raw_text = message.get("text")
                    msg_id = (
                        int(message["message_id"])
                        if message.get("message_id") is not None
                        else None
                    )
                    updates.append(
                        TelegramUpdate(
                            update_id=update_id,
                            chat_id=int(chat["id"]),
                            text=str(raw_text) if raw_text is not None else None,
                            message_id=msg_id,
                        )
                    )
        return updates

    def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        inline_keyboard: tuple[tuple[TelegramInlineButton, ...], ...] = (),
    ) -> int:
        """Send a message to chat_id with optional inline_keyboard markup."""
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if inline_keyboard:
            payload["reply_markup"] = {
                "inline_keyboard": [
                    [{"text": btn.text, "callback_data": btn.callback_data} for btn in row]
                    for row in inline_keyboard
                ]
            }
        timeout = self._request_timeout_sec if self._request_timeout_sec is not None else 15.0
        result = self._post_json("sendMessage", payload, timeout=timeout)
        if isinstance(result, dict) and result.get("message_id") is not None:
            return int(result["message_id"])
        return 0

    def answer_callback_query(
        self,
        callback_query_id: str,
        text: str | None = None,
    ) -> None:
        """Acknowledge an inline callback_query."""
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text is not None:
            payload["text"] = text
        timeout = self._request_timeout_sec if self._request_timeout_sec is not None else 15.0
        self._post_json("answerCallbackQuery", payload, timeout=timeout)
