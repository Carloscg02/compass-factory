"""TDD integration tests for UrllibTelegramClient, TelegramNotifier, and CompositeNotifier."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from compass_factory.adapters.notifiers import CompositeNotifier, TelegramNotifier
from compass_factory.adapters.telegram_client import TelegramApiError, UrllibTelegramClient
from compass_factory.core.models import NotificationEvent, TaskStatus, TelegramInlineButton


class _FakeTelegramServerState:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.responses: dict[str, tuple[int, dict[str, Any]]] = {}


@contextmanager
def _local_telegram_server() -> Iterator[tuple[str, _FakeTelegramServerState]]:
    state = _FakeTelegramServerState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            _ = (format, args)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length).decode("utf-8") if length else "{}"
            payload = json.loads(raw_body)
            state.requests.append((self.path, payload))

            status, body = state.responses.get(
                self.path,
                (200, {"ok": True, "result": {"message_id": 77}}),
            )
            encoded = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address
        yield f"http://{host}:{port}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_urllib_telegram_client_get_updates_send_message_and_answer_callback() -> None:
    token = "123456:SECRET_TEST_TOKEN"
    with _local_telegram_server() as (base_url, state):
        state.responses[f"/bot{token}/getUpdates"] = (
            200,
            {
                "ok": True,
                "result": [
                    {
                        "update_id": 1001,
                        "message": {
                            "message_id": 10,
                            "chat": {"id": 555001},
                            "text": "/status 5",
                        },
                    },
                    {
                        "update_id": 1002,
                        "callback_query": {
                            "id": "cb-abc",
                            "data": "approve:task-9",
                            "message": {
                                "message_id": 11,
                                "chat": {"id": 555001},
                            },
                        },
                    },
                ],
            },
        )
        state.responses[f"/bot{token}/sendMessage"] = (
            200,
            {"ok": True, "result": {"message_id": 888}},
        )
        state.responses[f"/bot{token}/answerCallbackQuery"] = (
            200,
            {"ok": True, "result": True},
        )

        client = UrllibTelegramClient(token, api_base_url=base_url, request_timeout_sec=5.0)
        updates = client.get_updates(offset=1000, timeout_sec=1)
        assert len(updates) == 2
        assert updates[0].update_id == 1001
        assert updates[0].chat_id == 555001
        assert updates[0].text == "/status 5"
        assert updates[0].message_id == 10

        assert updates[1].update_id == 1002
        assert updates[1].chat_id == 555001
        assert updates[1].callback_query_id == "cb-abc"
        assert updates[1].callback_data == "approve:task-9"
        assert updates[1].message_id == 11

        msg_id = client.send_message(
            555001,
            "Choose action",
            inline_keyboard=(
                (TelegramInlineButton(text="Approve", callback_data="approve:task-9"),),
            ),
        )
        assert msg_id == 888

        client.answer_callback_query("cb-abc", text="Done")

        assert state.requests[0] == (
            f"/bot{token}/getUpdates",
            {"timeout": 1, "allowed_updates": ["message", "callback_query"], "offset": 1000},
        )
        assert state.requests[1] == (
            f"/bot{token}/sendMessage",
            {
                "chat_id": 555001,
                "text": "Choose action",
                "reply_markup": {
                    "inline_keyboard": [[{"text": "Approve", "callback_data": "approve:task-9"}]]
                },
            },
        )
        assert state.requests[2] == (
            f"/bot{token}/answerCallbackQuery",
            {"callback_query_id": "cb-abc", "text": "Done"},
        )


def test_urllib_telegram_client_redacts_token_on_http_and_api_errors() -> None:
    token = "999999:SUPER_SECRET_BOT_TOKEN"
    with _local_telegram_server() as (base_url, state):
        state.responses[f"/bot{token}/sendMessage"] = (
            401,
            {"ok": False, "description": f"Unauthorized for {token}"},
        )
        client = UrllibTelegramClient(token, api_base_url=base_url, request_timeout_sec=5.0)
        with pytest.raises(TelegramApiError) as exc_info:
            client.send_message(123, "hello")
        assert token not in str(exc_info.value)
        assert "<redacted>" in str(exc_info.value)


def test_telegram_notifier_sends_inline_buttons_on_approval_and_pr_url() -> None:
    token = "111:TOKEN_FOR_NOTIFIER"
    with _local_telegram_server() as (base_url, state):
        client = UrllibTelegramClient(token, api_base_url=base_url, request_timeout_sec=5.0)
        notifier = TelegramNotifier(client=client, chat_ids=[42, 43])

        awaiting_evt = NotificationEvent(
            event_type="task_awaiting_approval",
            task_id="task-42",
            repo_path="/tmp/repo",
            title="Touch protected file",
            status=TaskStatus.AWAITING_APPROVAL,
            stage_id="risk_gate",
            total_cost_usd=0.0125,
            message="high_risk: protected path",
            created_at="2026-11-26T00:00:00+00:00",
            pr_url="https://github.com/org/repo/pull/42",
        )
        notifier.notify(awaiting_evt)

        assert len(state.requests) == 2
        for _path, payload in state.requests:
            assert "https://github.com/org/repo/pull/42" in payload["text"]
            assert "task-42" in payload["text"]
            buttons = payload["reply_markup"]["inline_keyboard"][0]
            assert [b["callback_data"] for b in buttons] == [
                "approve:task-42",
                "feedback:task-42",
                "cancel:task-42",
            ]

        state.requests.clear()
        completed_evt = NotificationEvent(
            event_type="task_completed",
            task_id="task-43",
            repo_path="/tmp/repo",
            title="Done task",
            status=TaskStatus.COMPLETED,
            stage_id="risk_gate",
            total_cost_usd=0.0,
            message="Task completed.",
            created_at="2026-11-26T00:00:00+00:00",
            pr_url="https://github.com/org/repo/pull/43",
        )
        notifier.notify(completed_evt)
        assert len(state.requests) == 2
        for _path, payload in state.requests:
            assert "reply_markup" not in payload
            assert "https://github.com/org/repo/pull/43" in payload["text"]


def test_composite_notifier_isolates_failures() -> None:
    delivered: list[str] = []

    class BrokenNotifier:
        def notify(self, event: NotificationEvent) -> None:
            raise RuntimeError("boom")

    class RecordingNotifier:
        def __init__(self, tag: str) -> None:
            self.tag = tag

        def notify(self, event: NotificationEvent) -> None:
            delivered.append(f"{self.tag}:{event.task_id}")

    composite = CompositeNotifier(
        [RecordingNotifier("first"), BrokenNotifier(), RecordingNotifier("second")]
    )
    evt = NotificationEvent(
        event_type="task_completed",
        task_id="t-1",
        repo_path="/tmp/repo",
        title="Demo",
        status=TaskStatus.COMPLETED,
        stage_id="risk_gate",
        total_cost_usd=0.0,
        message="ok",
        created_at="2026-11-26T00:00:00+00:00",
    )
    composite.notify(evt)
    assert delivered == ["first:t-1", "second:t-1"]
