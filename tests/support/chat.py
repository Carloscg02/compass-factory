"""Shared helpers for the chat tests: the scripted agent and an engine that cleans up."""

from __future__ import annotations

import asyncio
import functools
import json
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Sequence
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import uvicorn
from typer.testing import CliRunner

from compass_factory.adapters.acp_process import AcpProcess
from compass_factory.adapters.chat_service import create_chat_app
from compass_factory.adapters.chat_work import Copies
from compass_factory.adapters.sqlite_chat_store import SqliteChatStore
from compass_factory.cli import app as cli
from compass_factory.core.chat import ChatAgent, ChatEngine, ChatLimits, Launch

FAKE_AGENT = Path(__file__).with_name("fake_acp_agent.py")
FAST = ChatLimits(
    max_live=2, idle_close=60, silence_timeout=30, flush=0.01, cancel_grace=0.2, seen_grace=0.3
)


def async_test(function: Any) -> Any:
    """Run a coroutine test without a pytest plugin. Fixtures still work."""

    @functools.wraps(function)
    def run(*args: Any, **kwargs: Any) -> None:
        asyncio.run(function(*args, **kwargs))

    return run


def fake_agents(state_dir: Path, start_delay: float = 0) -> dict[str, ChatAgent]:
    def launch(repo: Path, own: Path | None = None, **more: str) -> Launch:
        # In a home of its own it remembers there, as the real ones do.
        env = {"FAKE_STATE": str(own or state_dir), "FAKE_START_DELAY": str(start_delay), **more}
        return Launch([sys.executable, "-I", str(FAKE_AGENT)], str(repo), env)

    def works(copy: Path, own: Path) -> Launch:
        return launch(copy, FAKE_WORKS=str(copy), FAKE_HOME=str(own))

    async def forget(session_id: str, own: Path | None = None) -> None:
        ((own or state_dir) / f"fake-{session_id}.json").unlink(missing_ok=True)

    async def sees(current: str) -> str | None:
        return "fake/con-vista"

    fake = ChatAgent("fake", "Simulado", launch, forget, sees, works=works, working_mode="auto")
    return {"fake": fake}


def build_engine(tmp_path: Path, limits: ChatLimits = FAST) -> ChatEngine:
    repo = tmp_path / "repo"
    blank = tmp_path / "blank"
    repo.mkdir(exist_ok=True)
    blank.mkdir(exist_ok=True)
    return ChatEngine(
        SqliteChatStore(tmp_path / "chat.db"),
        fake_agents(tmp_path),
        {"demo": repo},
        lambda launch, on_update, on_permission: AcpProcess(
            launch, tmp_path / "agent.log", on_update, on_permission
        ),
        limits,
        Copies(tmp_path / "work"),
        blank,
    )


def git(repo: Path, *args: str) -> str:
    author = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    argv = ["git", "-C", str(repo), *author, *args]
    return subprocess.run(argv, check=True, capture_output=True, text=True).stdout.strip()


def demo_repo(tmp_path: Path) -> Path:
    """The repository `demo`, with something in it and published in one of its own."""
    repo, origin = tmp_path / "repo", tmp_path / "origin.git"
    repo.mkdir(exist_ok=True)
    git(tmp_path, "init", "-q", "--bare", "-b", "master", str(origin))
    git(repo, "init", "-q", "-b", "master")
    (repo / "README.md").write_text("# Demo\n")
    (repo / ".gitignore").write_text("ignorado/\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "Primero")
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "master")
    return repo


@asynccontextmanager
async def running_engine(tmp_path: Path, limits: ChatLimits = FAST):
    engine = build_engine(tmp_path, limits)
    await engine.start()
    try:
        yield engine
    finally:
        await engine.stop()
        engine.store.close()


async def idle(engine: ChatEngine, thread_id: str, timeout: float = 15) -> None:
    async with asyncio.timeout(timeout):
        while engine.store.thread(thread_id)["status"] == "running":
            await asyncio.sleep(0.01)


def open_thread(engine: ChatEngine, text: str) -> str:
    return engine.open_thread("fake", "demo", uuid.uuid4().hex, text)["id"]


async def begin(engine: ChatEngine, text: str) -> str:
    """Open a thread and wait for its first answer."""
    thread_id = open_thread(engine, text)
    await idle(engine, thread_id)
    return thread_id


async def ask(engine: ChatEngine, thread_id: str, text: str) -> list[dict[str, Any]]:
    engine.send(thread_id, uuid.uuid4().hex, text)
    await idle(engine, thread_id)
    return engine.store.page(thread_id)


async def until(condition: Any, timeout: float = 5) -> None:
    async with asyncio.timeout(timeout):
        while not condition():
            await asyncio.sleep(0.01)


def bodies(items: list[dict[str, Any]], kind: str = "text") -> list[str]:
    return [item["body"] for item in items if item["kind"] == kind]


def js_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


class StreamClient:
    """What the page does with the event stream."""

    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {}
        self.cursor = 0
        self.gaps = 0

    def feed(self, chunk: str) -> None:
        for block in chunk.split("\n\n"):
            fields = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
            if "id" not in fields:
                continue
            data = json.loads(fields["data"])
            if fields["event"] == "item":
                known = self.items.get(data["id"])
                if not known or data["rev"] >= known["rev"]:
                    self.items[data["id"]] = data
            elif fields["event"] == "delta":
                item = self.items[data["id"]]
                if data["rev"] > item["rev"]:
                    self.gaps += js_length(item["body"]) != data["offset"]
                    item["body"] += data["text"]
                    item["rev"] = data["rev"]
            self.cursor = int(fields["id"])


TOKEN = "chat-token-de-prueba-0123456789abcdef"
WEB_TOKEN = "web-token-de-prueba-0123456789abcdef"


def build_kband(
    tmp_path: Path,
    monkeypatch: Any,
    chat_url: str | None,
    chat_token: str = TOKEN,
    extra: Sequence[str] = (),
) -> tuple[Any, str]:
    """The app exactly as `factory serve` builds it from its environment, and what it said."""
    captured = {}
    repo = tmp_path / "kband-repo"
    repo.mkdir(exist_ok=True)
    monkeypatch.setenv("COMPASS_WEB_TOKEN", WEB_TOKEN)
    if chat_url is None:
        monkeypatch.delenv("COMPASS_CHAT_URL", raising=False)
    else:
        monkeypatch.setenv("COMPASS_CHAT_URL", chat_url)
    monkeypatch.setenv("COMPASS_CHAT_TOKEN", chat_token)
    with monkeypatch.context() as patch:
        patch.setattr("uvicorn.run", lambda app, **kwargs: captured.update(app=app))
        result = CliRunner().invoke(
            cli, ["serve", "--repo", str(repo), "--db", str(tmp_path / "factory.db"), *extra]
        )
    assert result.exit_code == 0, result.output
    return captured["app"], result.output


def session(url: str) -> httpx.Client:
    return httpx.Client(base_url=url, headers={"Authorization": f"Bearer {WEB_TOKEN}"}, timeout=10)


@contextmanager
def serve(app: Any):
    """Run an ASGI app on a real port: streaming and disconnections behave as in production."""
    config = uvicorn.Config(app, port=0, log_level="error", timeout_graceful_shutdown=2)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("test server did not start")
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(10)


@contextmanager
def chat_world(tmp_path: Path, monkeypatch: Any, limits: ChatLimits = FAST, push: bool = False):
    """kband with the repository `demo`, its chat service, and a session."""
    engines = []

    def build():
        engines.append(build_engine(tmp_path, limits))
        return engines[0]

    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "master", str(repo)], check=True)
    author = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    commit = ["commit", "-q", "--allow-empty", "-m", "Primer cambio visible"]
    subprocess.run(["git", "-C", str(repo), *author, *commit], check=True)
    config = tmp_path / "factory.yaml"
    config.write_text(
        f"web:\n  repos:\n    demo: {repo}\n    solo-kband: {repo}\n"
        "budget:\n  max_order_calls: 6\n  max_month_calls: 30\n"
    )
    push_key = tmp_path / "push-key.pem" if push else None
    with serve(create_chat_app(build, TOKEN, push_key)) as chat_url:
        extra = ["--global-config", str(config)]
        app, _ = build_kband(tmp_path, monkeypatch, chat_url, extra=extra)
        with serve(app) as url, session(url) as http:
            yield SimpleNamespace(http=http, engine=engines[0], app=app, db=tmp_path / "factory.db")


def wait_idle(http: httpx.Client, prefix: str, thread_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 15
    while True:
        page = http.get(f"{prefix}/threads/{thread_id}").json()
        if page["thread"]["status"] == "idle":
            return page
        assert time.monotonic() < deadline, "the turn did not end"
        time.sleep(0.02)
