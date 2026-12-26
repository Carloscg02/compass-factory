"""The chat service over HTTP and its live stream (CA-1, 2, 3, 6, 7)."""

from __future__ import annotations

import asyncio
import json
import random
import time

import httpx
import pytest
from support.chat import (
    FAST,
    TOKEN,
    StreamClient,
    async_test,
    begin,
    build_engine,
    idle,
    open_thread,
    running_engine,
    serve,
    wait_idle,
)
from typer.testing import CliRunner

from compass_factory.adapters.chat_service import create_chat_app, stream
from compass_factory.cli import app as cli
from compass_factory.core.chat import ChatLimits

HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def service(tmp_path):
    def build():
        return build_engine(tmp_path, ChatLimits(max_live=1, flush=0.01))

    with serve(create_chat_app(build, TOKEN)) as url:
        with httpx.Client(base_url=url, headers=HEADERS, timeout=10) as http:
            yield http


def new_thread(http: httpx.Client, text: str, client_id: str = "envio-0001") -> httpx.Response:
    body = {"agent": "fake", "repo": "demo", "client_id": client_id, "text": text}
    return http.post("/api/threads", json=body)


def test_every_route_needs_the_token(service):
    assert httpx.get(f"{service.base_url}/api/health").status_code == 200
    for method, path in [
        ("GET", "/api/meta"),
        ("GET", "/api/threads"),
        ("POST", "/api/threads"),
        ("GET", "/api/threads/x"),
        ("POST", "/api/threads/x/messages"),
        ("POST", "/api/threads/x/cancel"),
        ("GET", "/api/threads/x/events"),
        ("GET", "/no-existe"),
    ]:
        for headers in ({}, {"Authorization": "Bearer otro"}, {"Authorization": f"Basic {TOKEN}"}):
            answer = httpx.request(method, f"{service.base_url}{path}", headers=headers)
            assert answer.status_code == 401, (method, path, headers)


def test_meta_shows_names_and_no_paths(service, tmp_path):
    meta = service.get("/api/meta").json()
    known = {"name": "fake", "label": "Simulado", "images": True, "billed": False}
    known["works"] = True
    assert meta["agents"] == [known]
    assert meta["repos"] == ["demo"]
    assert str(tmp_path) not in json.dumps(meta)


def test_thread_life_and_pages(service):
    made = new_thread(service, "hola")
    assert made.status_code == 201
    tid = made.json()["id"]
    assert "session_id" not in made.json()
    assert new_thread(service, "hola").json()["id"] == tid
    wait_idle(service, "/api", tid)
    page = service.get(f"/api/threads/{tid}", params={"limit": 2}).json()
    assert [item["kind"] for item in page["items"]] == ["text", "end"] and page["more"]
    older = service.get(f"/api/threads/{tid}", params={"before": 2}).json()
    assert [item["kind"] for item in older["items"]] == ["user"] and not older["more"]
    sent = service.post(
        f"/api/threads/{tid}/messages", json={"client_id": "envio-0002", "text": "otra"}
    )
    assert sent.status_code == 202
    assert wait_idle(service, "/api", tid)["items"][-2]["body"] == "Recibido: otra"
    assert [thread["id"] for thread in service.get("/api/threads").json()] == [tid]


def test_wrong_requests_are_explained(service):
    assert service.get("/api/threads/nada").status_code == 404
    assert new_thread(service, "   ").status_code == 422
    body = {"agent": "otro", "repo": "demo", "client_id": "envio-0003", "text": "hola"}
    assert service.post("/api/threads", json=body).status_code == 422
    assert (
        service.post("/api/threads", json={**body, "agent": "fake", "repo": "otro"}).status_code
        == 422
    )
    assert service.get("/api/threads").json() == []
    huge = "9" * 30
    for query in (f"before={huge}", f"since={huge}"):
        assert service.get(f"/api/threads/nada?{query}").status_code in (404, 422)

    tid = new_thread(service, "eco 500 10").json()["id"]
    busy = service.post(
        f"/api/threads/{tid}/messages", json={"client_id": "envio-0004", "text": "otra"}
    )
    assert busy.status_code == 409
    full = new_thread(service, "otra", "envio-0005")
    assert full.status_code == 429 and "Otro chat" in full.json()["detail"]
    assert service.post(f"/api/threads/{tid}/cancel", json={}).json() == {"cancelled": True}
    assert wait_idle(service, "/api", tid)["items"][-1]["data"]["reason"] == "cancelled"


def test_text_arrives_while_it_is_being_written(service):
    tid = new_thread(service, "eco 40 20").json()["id"]
    arrivals = []
    with service.stream("GET", f"/api/threads/{tid}/events") as events:
        assert events.headers["content-type"].startswith("text/event-stream")
        for line in events.iter_lines():
            if line == "event: delta":
                arrivals.append(time.monotonic())
            if '"kind": "end"' in line:
                break
    assert len(arrivals) > 10
    assert arrivals[-1] - arrivals[0] > 0.4


@pytest.mark.parametrize("seed", range(6))
@async_test
async def test_random_cuts_never_lose_or_repeat_text(tmp_path, seed):
    rng = random.Random(seed)
    async with running_engine(tmp_path, FAST) as engine:
        tid = open_thread(engine, "eco 150 4")
        client, cuts = StreamClient(), 0
        while engine.store.thread(tid)["status"] == "running":
            source = stream(engine, tid, client.cursor)
            for _ in range(rng.randint(1, 8)):
                client.feed(await anext(source))
                if engine.store.thread(tid)["status"] != "running":
                    break
            await source.aclose()
            cuts += 1
            await asyncio.sleep(rng.random() * 0.05)
        await idle(engine, tid)
        source = stream(engine, tid, client.cursor)
        client.feed(await anext(source))
        await source.aclose()
        assert cuts > 5 and client.gaps == 0
        got = sorted(client.items.values(), key=lambda item: item["pos"])
        keep = ("id", "body", "status")
        assert [[item[key] for key in keep] for item in got] == [
            [item[key] for key in keep] for item in engine.store.page(tid)
        ]


@pytest.mark.parametrize(
    ("token", "extra", "message"),
    [
        ("", [], "COMPASS_CHAT_TOKEN"),
        ("corto", [], "COMPASS_CHAT_TOKEN"),
        (TOKEN, ["--host", "0.0.0.0"], "loopback"),
        (TOKEN, ["--repo", "sin-igual"], "alias=path"),
        (TOKEN, ["--repo", "x=/no/existe"], "x"),
    ],
)
def test_command_refuses_unsafe_or_wrong_settings(tmp_path, monkeypatch, token, extra, message):
    monkeypatch.setenv("COMPASS_CHAT_TOKEN", token)
    monkeypatch.setattr("uvicorn.run", lambda *args, **kwargs: pytest.fail("it started"))
    base = ["chat-serve", "--repo", f"demo={tmp_path}", "--data-dir", str(tmp_path / "chat")]
    result = CliRunner().invoke(cli, [*base, *extra])
    assert result.exit_code == 1
    assert message in result.output
    assert token == "" or token not in result.output


def test_command_starts_the_service_on_loopback(tmp_path, monkeypatch):
    started = {}
    monkeypatch.setenv("COMPASS_CHAT_TOKEN", TOKEN)
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: started.update(kwargs))
    monkeypatch.setattr("compass_factory.adapters.chat_agents.find_opencode", lambda: None)
    data = tmp_path / "chat"
    result = CliRunner().invoke(
        cli, ["chat-serve", "--repo", f"demo={tmp_path}", "--data-dir", str(data)]
    )
    assert result.exit_code == 0, result.output
    assert started["host"] == "127.0.0.1"
    assert data.stat().st_mode & 0o777 == 0o700


@async_test
async def test_a_page_ahead_of_the_database_gets_everything_again(tmp_path):
    async with running_engine(tmp_path) as engine:
        tid = await begin(engine, "hola")
        events = stream(engine, tid, engine.store.rev + 50)
        assert "Recibido: hola" in await anext(events)
        await events.aclose()
