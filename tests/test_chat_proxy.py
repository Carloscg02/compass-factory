"""kband as the only door to the chat, with both servers really running (CA-8, CA-9)."""

from __future__ import annotations

import functools
import socket
import time

import httpx
import pytest
from support.chat import TOKEN, build_engine, build_kband, serve, session, wait_idle

from compass_factory.adapters import chat_proxy, chat_service
from compass_factory.adapters.chat_service import create_chat_app
from compass_factory.core.chat import ChatLimits


@pytest.fixture
def kband(tmp_path, monkeypatch):
    return functools.partial(build_kband, tmp_path, monkeypatch)


@pytest.fixture
def chat(tmp_path):
    def build():
        return build_engine(tmp_path, ChatLimits(max_live=1, flush=0.01))

    with serve(create_chat_app(build, TOKEN)) as url:
        yield url


def first_message(text: str) -> dict[str, str]:
    return {"agent": "fake", "repo": "demo", "client_id": "envio-0001", "text": text}


def test_without_a_session_nothing_passes(kband, chat):
    app, _ = kband(chat)
    with serve(app) as url:
        for method, path in [
            ("GET", "status"),
            ("GET", "meta"),
            ("GET", "threads"),
            ("POST", "threads"),
            ("GET", "threads/" + "a" * 32 + "/events"),
            ("GET", "accounts"),
            ("POST", "accounts/claude/login"),
            ("DELETE", "accounts/claude"),
        ]:
            assert httpx.request(method, f"{url}/api/chat/{path}").status_code == 401
            # The internal token is not a way into kband either.
            stolen = {"Authorization": f"Bearer {TOKEN}"}
            answer = httpx.request(method, f"{url}/api/chat/{path}", headers=stolen)
            assert answer.status_code == 401


def test_whole_conversation_through_kband(kband, chat):
    app, _ = kband(chat)
    with serve(app) as url, session(url) as http:
        assert http.get("/api/chat/status").json() == {"enabled": True}
        assert http.get("/api/chat/meta").json()["repos"] == ["demo"]
        made = http.post("/api/chat/threads", json=first_message("eco 40 20"))
        assert made.status_code == 201
        tid = made.json()["id"]

        arrivals = []
        with http.stream("GET", f"/api/chat/threads/{tid}/events?since=0") as events:
            assert events.headers["content-type"].startswith("text/event-stream")
            assert events.headers["x-accel-buffering"] == "no"
            for line in events.iter_lines():
                if line == "event: delta":
                    arrivals.append(time.monotonic())
                if '"kind": "end"' in line:
                    break
        assert len(arrivals) > 10
        assert arrivals[-1] - arrivals[0] > 0.4

        page = wait_idle(http, "/api/chat", tid)
        assert [item["kind"] for item in page["items"]] == ["user", "note", "text", "end"]
        older = http.get(f"/api/chat/threads/{tid}", params={"before": 2}).json()
        assert [item["kind"] for item in older["items"]] == ["user"]
        # Errors of the service arrive with their status and explanation.
        assert http.get("/api/chat/threads/" + "a" * 32).status_code == 404
        wrong = http.post("/api/chat/threads", json={**first_message("hola"), "agent": "otro"})
        assert wrong.status_code == 422
        assert TOKEN not in str(page) and TOKEN not in str(made.headers)


def test_only_known_routes_and_json_are_relayed(kband, chat):
    app, _ = kband(chat)
    with serve(app) as url, session(url) as http:
        for path in ["health", "threads/../health", "threads/%2e%2e/meta", "threads/x/events", "x"]:
            assert http.get(f"/api/chat/{path}").status_code == 404, path
        form = {"Content-Type": "text/plain"}
        tid = "a" * 32
        for path, refusal in [("threads", 422), (f"threads/{tid}/cancel", 415)]:
            answer = http.post(f"/api/chat/{path}", content="{}", headers=form)
            assert answer.status_code == refusal, path
        big = {**first_message("hola"), "text": "a" * 300_000}
        assert http.post("/api/chat/threads", json=big).status_code == 422
        assert http.post(f"/api/chat/threads/{tid}/cancel", json=big).status_code == 413


def test_the_accounts_go_through_kband(kband, chat):
    app, _ = kband(chat)
    with serve(app) as url, session(url) as http:
        assert http.get("/api/chat/accounts").json() == []
        for order in ("login", "code", "stop"):
            path = f"/api/chat/accounts/claude/{order}"
            answer = http.post(path, json={"code": "abcd"})
            # The service answers, not kband: there is none installed here.
            assert answer.json()["detail"] == "Este agente no está instalado."
            assert http.post(path, content="{}").status_code == 415
        answer = http.delete("/api/chat/accounts/claude")
        assert answer.json()["detail"] == "Este agente no está instalado."
        for path in ("accounts/claude/otra", "accounts/a/b/login", "accounts/A1/login"):
            assert http.post(f"/api/chat/{path}", json={}).status_code == 404


def test_closing_the_page_frees_the_stream(kband, tmp_path):
    engines = []

    def build():
        engines.append(build_engine(tmp_path))
        return engines[0]

    with serve(create_chat_app(build, TOKEN)) as chat_url:
        app, _ = kband(chat_url)
        with serve(app) as url, session(url) as http:
            tid = http.post("/api/chat/threads", json=first_message("eco 300 10")).json()["id"]
            with http.stream("GET", f"/api/chat/threads/{tid}/events") as events:
                next(events.iter_lines())
                assert engines[0].hub.listeners(tid) == 1
            deadline = time.monotonic() + 5
            while engines[0].hub.listeners(tid):
                assert time.monotonic() < deadline, "the relay kept the stream open"
                time.sleep(0.02)


def test_chat_down_is_explained_and_kband_goes_on(kband):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]
    app, _ = kband(f"http://127.0.0.1:{free}")
    with serve(app) as url, session(url) as http:
        answer = http.get("/api/chat/threads")
        assert answer.status_code == 503
        assert "chat" in answer.json()["detail"].lower()
        assert http.get("/api/chat/threads/" + "a" * 32 + "/events").status_code == 503
        assert http.get("/api/chat/status").json() == {"enabled": True}
        assert http.get("/api/tasks").status_code == 200


def test_wrong_internal_token_is_not_mistaken_for_an_expired_session(kband, chat):
    app, _ = kband(chat, "otro-token-distinto-0123456789abcdef")
    with serve(app) as url, session(url) as http:
        # A 401 here would log the person out of kband.
        assert http.get("/api/chat/threads").status_code == 503


def test_the_relay_waits_longer_than_the_pings():
    assert chat_proxy._TIMEOUT.read > 2 * chat_service.KEEPALIVE


def test_open_kband_with_chat_warns(kband):
    _, output = kband("http://127.0.0.1:8788", extra=["--insecure-dev"])
    assert "--insecure-dev" in output


def test_without_configuration_there_is_no_chat(kband):
    app, _ = kband(None)
    with serve(app) as url, session(url) as http:
        assert http.get("/api/chat/status").json() == {"enabled": False}
        assert http.get("/api/chat/threads").status_code == 404


@pytest.mark.parametrize(
    ("chat_url", "token"),
    [
        ("http://127.0.0.1:8788", "corto"),
        ("http://example.com:8788", TOKEN),
        ("https://127.0.0.1:8788", TOKEN),
        ("sin sentido", TOKEN),
    ],
)
def test_wrong_configuration_disables_the_chat_and_says_so(kband, chat_url, token):
    app, output = kband(chat_url, token)
    assert "COMPASS_CHAT" in output
    assert token not in output
    with serve(app) as url, session(url) as http:
        assert http.get("/api/chat/status").json() == {"enabled": False}
