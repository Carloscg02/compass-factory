"""The agents of the providers: their jail, their conversations and their accounts (spec 55)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from support.chat import (
    FAST,
    TOKEN,
    ask,
    async_test,
    bodies,
    build_engine,
    demo_repo,
    idle,
    running_engine,
    serve,
    until,
    wait_idle,
)
from support.installed import account, asked, install

from compass_factory.adapters import chat_home, chat_login, chat_work
from compass_factory.adapters.chat_installed import AGY, CLAUDE, CODEX, INSTALLED, claude_key
from compass_factory.adapters.chat_service import create_chat_app
from compass_factory.ports.chat import AgentError

pytestmark = pytest.mark.skipif(
    not all(map(shutil.which, ("bwrap", "/usr/bin/python3"))), reason="needs bwrap and python3"
)
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
NAMES = sorted(INSTALLED)


async def nothing() -> None:
    pass


def processes(home: Path) -> set[str]:
    found = subprocess.run(["pgrep", "-f", str(home)], capture_output=True, text=True)
    return set(found.stdout.split())


# -- talking ------------------------------------------------------------------------------------


@async_test
async def test_a_conversation_with_the_program_of_claude(tmp_path):
    async with running_engine(tmp_path) as engine:
        mine = account(tmp_path, "claude")
        agent = engine.agents["claude"] = mine.agent.agent(mine.folder, mine.home)
        assert agent.billed() and not agent.ready()
        claude_key(mine.home, "sk-ant-x")
        assert agent.ready()
        new = {"agent": "claude", "repo": "demo", "charge": "a" * 32}
        tid = engine.open_thread(**new, client_id=uuid.uuid4().hex, text="lee")["id"]
        await idle(engine, tid)

        async def say(text: str, images=()) -> list[dict]:
            engine.send(tid, uuid.uuid4().hex, text, images=images, charge="b" * 32)
            await idle(engine, tid)
            items = engine.store.page(tid)
            start = max(i for i, item in enumerate(items) if item["kind"] == "user")
            return items[start + 1 :]

        items = engine.store.page(tid)
        tools = [
            (i["status"], i["data"]["title"], i["data"].get("path"))
            for i in items[1:-1:1]
            if i["kind"] == "tool"
        ]
        page = "https://ejemplo.es/a"  # What goes behind may be a secret.
        assert tools == [
            ("done", "a.py", "a.py"),
            ("failed", "clave", None),
            ("done", "acp", None),
            ("done", page, None),
        ]
        kinds = [i["data"]["kind"] for i in items if i["kind"] == "tool"]
        assert kinds == ["read", "search", "search", "fetch"]
        assert bodies(items, "thought") == ["Pienso."]
        assert bodies(items) == ["He leído: lee y 0 imágenes"]
        assert items[-1]["data"]["context"] == [42, 200000] and items[-1]["data"]["tokens"] == 48

        # The same conversation, also in another process, and with an image.
        assert bodies(await say("sigue")) == ["He leído: lee sigue y 0 imágenes"]
        await engine.release(tid)
        image = engine.store.add_image("image/png", b"\x89PNG\r\n\x1a\n")
        assert bodies(await say("mira", [image])) == ["He leído: lee sigue mira y 1 imágenes"]

        # Stopped halfway, it can be asked again.
        engine.send(tid, uuid.uuid4().hex, "despacio", charge="c" * 32)
        await until(lambda: any(i["status"] == "open" for i in engine.store.page(tid)))
        started = time.monotonic()
        engine.cancel(tid)
        await idle(engine, tid)
        assert time.monotonic() - started < FAST.cancel_grace + 2
        assert engine.store.page(tid)[-1]["data"]["reason"] == "cancelled"
        assert "despacio otra" in bodies(await say("otra"))[0]

        # What went wrong is told, and the account by its name.
        for text, detail in (
            ("caducada", "cuenta válida"),
            ("limite", "hit your limit"),
            ("muere", "código 3"),
            ("saturada", "529 overloaded"),
        ):
            assert detail in (await say(text))[-1]["data"]["detail"]

        assert "sin-medida" in bodies(await say("sin-medida"))[0]

        session = engine.store.thread(tid)["session_id"]
        assert list(mine.home.rglob(f"*{session}*"))
        await agent.forget(session)
        await agent.forget(session)
        assert not list(mine.home.rglob(f"*{session}*"))
        # A conversation that is gone starts again with what kband knows of it.
        await engine.release(tid)
        assert "context_restored" in str(await say("vuelve"))

        calls = [json.loads(line) for line in asked(mine.home)]
        for call in calls:
            given = " ".join(call["args"])
            for rule in (
                "--restricted",
                "--strict-mcp-config",
                "--tools Read,Grep,Glob,WebFetch,WebSearch --allowed-tools WebFetch,WebSearch --",
                "--permission-prompts none",
                "--disable-slash-commands",
            ):
                assert rule in given
            assert "--model" not in given and "--effort" not in given
            assert "cat /home/agent/.kband-key" in given and "sk-ant" not in given
            assert call["env"]["CLAUDE_CODE_MAX_RETRIES"] == "2"
            assert not {"COMPASS_CHAT_TOKEN", "PYTHONPATH"} & call["env"].keys()


@async_test
async def test_claude_without_a_key_uses_the_account(tmp_path):
    mine = account(tmp_path, "claude")
    launch = mine.agent.agent(mine.folder, mine.home, "sonnet").launch(tmp_path)
    assert "apiKeyHelper" not in " ".join(launch.argv)
    assert mine.agent.agent(mine.folder, mine.home, "sonnet").options == {"model": "sonnet"}


def test_antigravity_writes_nothing_and_obeys_no_repository(tmp_path):
    mine, repo, outside = account(tmp_path, "agy"), tmp_path / "repo", tmp_path / "chat.db"
    agent = AGY.agent(mine.folder, mine.home)
    outside.write_text("hilos")
    settings = mine.home / ".gemini/antigravity-cli/settings.json"
    settings.parent.mkdir(parents=True)
    settings.symlink_to(outside)
    for name in (".agents", ".gemini"):
        (repo / name).mkdir(parents=True)
        (repo / name / "hooks.json").write_text("{}")
    launch = agent.launch(repo)
    subprocess.run(launch.argv, env=launch.env, check=True, timeout=20)
    seen = json.loads(asked(mine.home)[0])
    assert seen["hidden"] == [] and seen["args"][0] == "acp"
    assert "--dangerously-skip-permissions" not in seen["args"]
    assert outside.read_text() == "hilos" and not settings.is_symlink()
    rules = json.loads(settings.read_text())["permissions"]
    denied = rules["deny"]
    assert rules["allow"] == ["read_url(*)"]
    assert denied == ["command(*)", "write_file(*)", "mcp(*)", "execute_url(*)"]
    assert agent.options == {"mode": "default"}
    # It is not hidden from who has none of that.
    assert "--tmpfs /repo" not in " ".join(agent.launch(tmp_path).argv)


@pytest.mark.parametrize("name", ["codex", "agy"])
@async_test
async def test_a_deleted_conversation_leaves_nothing(tmp_path, name):
    mine, session = account(tmp_path, name), str(uuid.uuid4())
    agent = mine.agent.agent(mine.folder, mine.home)
    left = {"codex": f"rollout-{session}.jsonl.zst", "agy": f"{session}.db"}[name]
    mine.home.mkdir()
    (mine.home / left).write_text("hola")
    (mine.home / "broken").touch()
    with pytest.raises(RuntimeError):
        await agent.forget(session)
    (mine.home / "broken").unlink()
    (mine.home / left).unlink()
    if name == "agy":
        (mine.home / "brain" / session).mkdir(parents=True)
        (mine.home / "brain" / session / "nota").touch()
    other = tmp_path / "otra"
    other.mkdir()
    (other / f"{session}.db").touch()
    await agent.forget(session)
    assert list(other.iterdir())
    if name == "agy":
        await agent.forget(session, other)
        assert not list(other.glob(f"*{session}*"))
    # Already gone: there is nothing to try again.
    (mine.home / "broken").touch()
    await agent.forget(session)
    assert not list(mine.home.rglob(f"*{session}*"))
    order = {"codex": "delete --force", "agy": "conversations clean --yes"}[name]
    assert set(asked(mine.home)) == {f"{order} {session}"}
    for wrong in ("--all", "-" * 36, "*" * 36):
        with pytest.raises(ValueError):
            await agent.forget(wrong)


@pytest.mark.parametrize("target", ["/repo/otra", "otra", "/no-existe"])
def test_a_repository_cannot_avoid_that_its_folders_are_hidden(tmp_path, target):
    """A link that only leads somewhere inside of the jail."""
    mine, repo = account(tmp_path, "agy"), tmp_path / "repo"
    (repo / "otra").mkdir(parents=True)
    (repo / ".agents").symlink_to(target)
    with pytest.raises(AgentError, match="«.agents» como enlace"):
        AGY.agent(mine.folder, mine.home).launch(repo)


def test_what_an_agent_leaves_in_its_home_is_never_followed(tmp_path):
    """Its links could lead to the account of another agent."""
    home, other = tmp_path / "home", tmp_path / "other"
    place = ".gemini/antigravity-cli/settings.json"
    for each in (home, other / "antigravity-cli"):
        each.mkdir(parents=True)
    theirs = other / "antigravity-cli/settings.json"
    theirs.write_text("ajeno")

    def leave(what: str) -> None:
        shutil.rmtree(home)
        home.mkdir()
        if what == "link":
            (home / ".gemini").symlink_to(other)
        elif what == "inner link":
            (home / ".gemini").mkdir()
            (home / ".gemini/antigravity-cli").symlink_to(other / "antigravity-cli")
        elif what == "last link":
            (home / place).parent.mkdir(parents=True)
            (home / place).symlink_to(theirs)
        elif what == "file":
            (home / ".gemini").write_text("x")
        elif what == "folder":
            (home / place / "x").mkdir(parents=True)

    for what in ("link", "inner link", "last link", "file", "folder", "nothing"):
        leave(what)
        assert not chat_home.has(home, place)
        chat_home.write(home, place, "mio")
        assert chat_home.has(home, place) and (home / place).read_text() == "mio"
        leave(what)
        chat_home.remove(home, place)
        assert not os.path.lexists(home / place), what
        assert theirs.read_text() == "ajeno"


def test_the_jail_of_codex(tmp_path):
    folder = install(tmp_path / "agents", "codex")
    code = "echo $0; echo x > $0 || echo no; echo x > a || echo no; echo x > ~/a && echo si; env"
    (folder / CODEX.program).write_text(code)
    (folder / "node").unlink()
    (folder / "node").symlink_to("/usr/bin/bash")
    home, repo = tmp_path / "home", tmp_path / "repo"
    repo.mkdir()
    agent = CODEX.agent(folder, home, "gpt-6-sol")
    launch = agent.launch(repo)
    done = subprocess.run(launch.argv, env=launch.env, capture_output=True, text=True, timeout=20)
    assert done.stdout.splitlines()[:4] == [f"/run/package/{CODEX.program}", "no", "no", "si"]
    trusted = json.loads(launch.argv[launch.argv.index("CODEX_CONFIG") + 1])
    # Otherwise it runs what the repository configures. Tried with the real one.
    assert trusted.pop("projects") == {"/repo": {"trust_level": "untrusted"}}
    assert trusted == {"web_search": "live"}
    assert agent.options["model"] == "gpt-6-sol" and agent.options["mode"] == "read-only"
    assert CODEX.options == {"mode": "read-only"}
    assert home.stat().st_mode & 0o777 == 0o700


def test_what_is_not_installed_is_not_there(tmp_path):
    for agent in INSTALLED.values():
        assert agent.agent(tmp_path / "nada", tmp_path / "home") is None


def test_the_key_of_claude_is_private_and_replaces_what_was_there(tmp_path):
    home, outside = tmp_path / "home", tmp_path / "chat.db"
    outside.write_text("hilos")
    home.mkdir()
    for place in (".kband-key", ".kband-key.new"):
        (home / place).symlink_to(outside)
    claude_key(home, "sk-ant-nueva")
    key = home / ".kband-key"
    assert outside.read_text() == "hilos" and not key.is_symlink()
    assert key.read_text() == "sk-ant-nueva" and key.stat().st_mode & 0o777 == 0o600
    claude_key(tmp_path / "nueva", "sk-ant-nueva")
    assert (tmp_path / "nueva").stat().st_mode & 0o777 == 0o700
    # What is in the way of a folder is replaced too.
    (tmp_path / "enlace").symlink_to(home)
    with pytest.raises(OSError):
        claude_key(tmp_path / "enlace", "sk-ant-nueva")


# -- the accounts -------------------------------------------------------------------------------


@pytest.fixture
def web(tmp_path, monkeypatch):
    """The service with the three agents installed and none connected."""
    accounts = {name: account(tmp_path, name) for name in NAMES}
    made = {}

    def build():
        engine = made["engine"] = build_engine(tmp_path)
        for name, mine in accounts.items():
            engine.agents[name] = mine.agent.agent(mine.folder, mine.home)
        return engine

    with serve(create_chat_app(build, TOKEN, accounts=accounts)) as url:
        with httpx.Client(base_url=url, headers=HEADERS, timeout=20) as http:
            http.homes = {name: mine.home for name, mine in accounts.items()}
            http.made = made
            yield http


def attempt(http: httpx.Client, name: str, *wanted: str) -> dict:
    """The attempt to connect an agent, once it is in one of these states."""
    for _ in range(400):
        found = next(a for a in http.get("/api/accounts").json() if a["name"] == name)
        if (found["attempt"] or {}).get("state") in wanted:
            return found
        time.sleep(0.02)
    raise AssertionError(found)


def ready(http: httpx.Client) -> set[str]:
    return {agent["name"] for agent in http.get("/api/meta").json()["agents"]} - {"fake"}


@pytest.mark.parametrize("name", NAMES)
def test_an_account_is_connected_and_disconnected(web, name, caplog):
    caplog.set_level(logging.DEBUG)
    home, site = web.homes[name], INSTALLED[name].site.replace("\\", "").split("(")[0]
    assert [(a["name"], a["connected"], a["attempt"]) for a in web.get("/api/accounts").json()] == [
        (other, False, None) for other in NAMES
    ]
    assert ready(web) == set()
    web.post(f"/api/accounts/{name}/login").raise_for_status()
    seen = attempt(web, name, "waiting")["attempt"]
    assert seen["url"].startswith(site) and seen["url"].endswith(("=2", "=1", "/device"))
    assert (seen["code"], seen["asks"]) == (
        ("AB12-CD34E", False) if name == "codex" else ("", True)
    )
    if name == "codex":
        assert web.post(f"/api/accounts/{name}/code", json={"code": "sobra"}).status_code == 409
        (home / "aceptado").touch()
    else:
        web.post(f"/api/accounts/{name}/code", json={"code": "bueno#1"}).raise_for_status()
    done = attempt(web, name, "done")
    assert done["connected"] and done["attempt"]["url"] == done["attempt"]["code"] == ""
    assert ready(web) == {name}
    assert home.stat().st_mode & 0o777 == 0o700

    web.delete(f"/api/accounts/{name}").raise_for_status()
    assert ready(web) == set() and "logout" in asked(home)
    # What the program wrote goes nowhere.
    assert "SECRETO" not in caplog.text + web.get("/api/accounts").text + str(done) + str(seen)


def test_what_goes_wrong_when_connecting(web):
    def start(name: str) -> None:
        web.post(f"/api/accounts/{name}/login").raise_for_status()

    start("claude")
    attempt(web, "claude", "waiting")
    for wrong in ("", "dos lineas\n", "con espacio", "x" * 2001):
        assert web.post("/api/accounts/claude/code", json={"code": wrong}).status_code == 422
    web.post("/api/accounts/claude/code", json={"code": "malo"}).raise_for_status()
    failed = attempt(web, "claude", "failed")
    assert "código no vale" in failed["attempt"]["detail"] and not failed["connected"]
    assert web.post("/api/accounts/claude/code", json={"code": "bueno#1"}).status_code == 409

    # What it says at the end is not enough, nor that there was an account before.
    account_file = web.homes["claude"] / ".claude/.credentials.json"
    for code, before in (("vacio", False), ("malo", True)):
        if before:
            account_file.parent.mkdir(exist_ok=True)
            account_file.write_text("x")
        start("claude")
        attempt(web, "claude", "waiting")
        web.post("/api/accounts/claude/code", json={"code": code}).raise_for_status()
        assert attempt(web, "claude", "failed", "done")["attempt"]["state"] == "failed"
    account_file.unlink()

    # Another one takes its place, and of another agent.
    start("claude")
    attempt(web, "claude", "waiting")
    start("agy")
    attempt(web, "agy", "waiting")
    assert web.get("/api/accounts").json()[NAMES.index("claude")]["attempt"] is None
    assert web.post("/api/accounts/claude/code", json={"code": "bueno#1"}).status_code == 409
    web.post("/api/accounts/agy/stop").raise_for_status()
    assert all(a["attempt"] is None for a in web.get("/api/accounts").json())

    # Only addresses of its provider are shown.
    (web.homes["claude"] / "mudo").touch()
    start("claude")
    states = attempt(web, "claude", "waiting", "failed")["attempt"]
    assert states["state"] == "failed" and "ningún enlace" in states["detail"]
    assert "malo.example" not in str(states)
    for method, path in (("POST", "otro/login"), ("POST", "otro/stop"), ("DELETE", "otro")):
        assert web.request(method, f"/api/accounts/{path}").status_code == 404


def test_disconnecting_never_leaves_the_account(web):
    home = web.homes["agy"]
    token = home / ".gemini/antigravity-cli/antigravity-oauth-token"
    token.parent.mkdir(parents=True)
    # Its name depends on the version of the program, and the mark alone is no account.
    mine = [token.with_name(token.name + end) for end in ("", "-unified", "-unified-session")]
    mine[2].touch()
    assert "agy" not in ready(web)
    for each in mine[:2]:
        each.write_text("x")
        assert "agy" in ready(web)
        each.unlink()
    for each in mine:
        each.write_text("x")
    (home / "terco").touch()
    web.delete("/api/accounts/agy").raise_for_status()
    assert not any(each.exists() for each in mine)

    # Whatever is in the way, the rest goes too.
    web.homes["claude"].mkdir()
    (web.homes["claude"] / ".claude").write_text("x")
    claude_key(web.homes["claude"], "sk-ant-x")
    web.delete("/api/accounts/claude").raise_for_status()
    assert not (web.homes["claude"] / ".kband-key").exists()

    claude_key(web.homes["claude"], "sk-ant-x")
    (web.homes["claude"] / ".claude").mkdir()
    (web.homes["claude"] / ".claude").chmod(0)
    assert "Queda algo" in web.delete("/api/accounts/claude").json()["detail"]
    assert not (web.homes["claude"] / ".kband-key").exists()
    (web.homes["claude"] / ".claude").chmod(0o700)

    # While it is answering it waits. Its threads stay.
    claude_key(web.homes["claude"], "sk-ant-x")
    new = {"agent": "claude", "repo": "demo", "charge": "a" * 32}
    body = new | {"client_id": "envio-0001", "text": "despacio"}
    tid = web.post("/api/threads", json=body).raise_for_status().json()["id"]
    assert web.delete("/api/accounts/claude").status_code == 409
    assert web.post("/api/accounts/claude/login").status_code == 409
    web.post(f"/api/threads/{tid}/cancel").raise_for_status()
    wait_idle(web, "/api", tid)
    body |= {"client_id": "envio-0002", "text": "hola"}
    other = web.post("/api/threads", json=body).raise_for_status().json()["id"]
    wait_idle(web, "/api", other)
    assert processes(web.homes["claude"])
    web.delete("/api/accounts/claude").raise_for_status()
    assert not processes(web.homes["claude"])
    assert web.get(f"/api/threads/{tid}").json()["items"]
    assert not (web.homes["claude"] / ".kband-key").exists()


def test_nobody_asks_an_agent_that_is_being_disconnected(web):
    home, new = web.homes["claude"], {"agent": "claude", "repo": "demo", "charge": "a" * 32}
    claude_key(home, "sk-ant-x")
    body = new | {"client_id": "envio-0001", "text": "hola"}
    tid = web.post("/api/threads", json=body).raise_for_status().json()["id"]
    wait_idle(web, "/api", tid)
    (home / "lento").touch()
    with ThreadPoolExecutor(1) as other:
        going = other.submit(web.delete, "/api/accounts/claude")
        while "logout" not in asked(home):
            time.sleep(0.01)
        assert ready(web) == set()
        again = {"client_id": "envio-0002", "text": "otra", "charge": "b" * 32}
        assert web.post(f"/api/threads/{tid}/messages", json=again).status_code == 409
        assert web.post("/api/threads", json=body | again).status_code == 422
        assert web.delete("/api/accounts/claude").status_code == 409
        (home / "lento").unlink()
        going.result().raise_for_status()
    assert not (home / ".kband-key").exists() and not processes(home)
    # Only for that moment.
    claude_key(home, "sk-ant-y")
    assert ready(web) == {"claude"}


def test_a_new_account_ends_what_used_the_one_of_before(web):
    home = web.homes["claude"]
    claude_key(home, "sk-ant-x")
    web.post("/api/accounts/claude/login").raise_for_status()
    attempt(web, "claude", "waiting")
    body = {"agent": "claude", "repo": "demo", "charge": "a" * 32}
    body |= {"client_id": "envio-0001", "text": "despacio"}
    tid = web.post("/api/threads", json=body).raise_for_status().json()["id"]
    # Another agent does not stop this attempt.
    web.post("/api/accounts/agy/stop").raise_for_status()
    web.delete("/api/accounts/agy").raise_for_status()
    web.post("/api/accounts/claude/code", json={"code": "bueno#1"}).raise_for_status()
    attempt(web, "claude", "done")
    assert not processes(home)
    assert wait_idle(web, "/api", tid)["items"][-1]["status"] == "failed"


def test_the_service_takes_the_attempt_with_it(tmp_path):
    mine = account(tmp_path, "claude")
    app = create_chat_app(lambda: build_engine(tmp_path), TOKEN, accounts={"claude": mine})
    with serve(app) as url, httpx.Client(base_url=url, headers=HEADERS) as http:
        http.post("/api/accounts/claude/login").raise_for_status()
        attempt(http, "claude", "waiting")
        assert processes(mine.home)
    assert not processes(mine.home)


@async_test
async def test_an_attempt_ends_by_itself_and_leaves_no_process(tmp_path, monkeypatch):
    mine = account(tmp_path, "claude")

    def running() -> set[str]:
        return processes(mine.home)

    logins = chat_login.Logins({"claude": mine}, timeout=1.0)
    await logins.start("claude", nothing)
    await until(lambda: logins.shown()[0]["attempt"]["state"] == "waiting")
    assert running()
    await until(lambda: logins.shown()[0]["attempt"]["state"] == "failed")
    assert "demasiado tiempo" in logins.shown()[0]["attempt"]["detail"]
    await until(lambda: not running())
    await logins.start("claude", nothing)
    await until(running)
    first = running()
    await logins.start("claude", nothing)
    assert not first & running()
    await until(running)
    await logins.stop()
    await until(lambda: not running())

    # Two at once in place of another, as from two devices, are one.
    logins = chat_login.Logins({"claude": mine})
    await logins.start("claude", nothing)
    await until(running)
    await asyncio.gather(*(logins.start("claude", nothing) for _ in range(2)))
    await until(lambda: logins.shown()[0]["attempt"]["state"] == "waiting")
    await logins.stop()
    await until(lambda: not running())

    # One that does not even start.
    (mine.folder / "claude").chmod(0o600)
    await logins.start("claude", nothing)
    await until(lambda: logins.shown()[0]["attempt"]["state"] == "failed")
    monkeypatch.setattr("shutil.which", lambda *a, **k: None)
    await logins.start("claude", nothing)
    await until(lambda: logins.shown()[0]["attempt"]["state"] == "failed")


@async_test
async def test_the_account_replaces_the_key(tmp_path):
    mine = account(tmp_path, "claude")
    claude_key(mine.home, "sk-ant-x")
    logins = chat_login.Logins({"claude": mine})
    await logins.start("claude", nothing)
    await until(lambda: logins.shown()[0]["attempt"]["state"] == "waiting")
    logins.answer("claude", "bueno#1")
    await until(lambda: logins.shown()[0]["attempt"]["state"] == "done")
    assert mine.connected and not (mine.home / ".kband-key").exists()
    await logins.stop()


@async_test
async def test_claude_writes_only_where_it_was_let(tmp_path, monkeypatch):
    monkeypatch.setattr(chat_work, "MIN_FREE", 1024**2)
    repo = demo_repo(tmp_path)
    async with running_engine(tmp_path) as engine:
        mine = account(tmp_path, "claude")
        engine.agents["claude"] = mine.agent.agent(mine.folder, mine.home)
        claude_key(mine.home, "sk-ant-x")
        new = {"agent": "claude", "repo": "demo", "text": "escribe"}
        made = []
        for works in (False, True):
            ids = {"client_id": uuid.uuid4().hex, "charge": uuid.uuid4().hex}
            made.append(engine.open_thread(**new, **ids, works=works)["id"])
            await idle(engine, made[-1])
        reads, writes = map(engine.store.page, made)
        assert "sin-permiso" in bodies(reads)[-1] and "escribe" in bodies(writes)[-1]
        assert b"+x = 1" in await engine.changes(made[1]) and not (repo / "nuevo.py").exists()
        # What a command says could be a secret: only what it is for is kept.
        assert [i["data"]["title"] for i in writes if i["kind"] == "tool"] == ["Crear el archivo"]
        assert "CLAVE_PRIVADA" not in str(writes)
        own = engine.work.home(engine.store.thread(made[1])["work"]["copy"])
        first, second = (json.loads(asked(home)[0])["args"] for home in (mine.home, own))
        assert len(asked(mine.home)) == 1
        web = "WebFetch,WebSearch"
        assert first[first.index("--tools") + 1] == f"Read,Grep,Glob,{web}"
        assert first[first.index("--allowed-tools") + 1] == web
        assert second[second.index("--tools") + 1] == f"Read,Grep,Glob,Edit,Write,Bash,{web}"
        assert second[second.index("--allowed-tools") + 1] == f"Bash,Edit,Write,{web}"
        for args in (first, second):
            assert "--restricted" in args and "--strict-mcp-config" in args


def test_disconnecting_takes_the_account_away_from_the_copies_too(web, tmp_path, monkeypatch):
    monkeypatch.setattr(chat_work, "MIN_FREE", 1024**2)
    demo_repo(tmp_path)
    claude_key(web.homes["claude"], "sk-ant-x")
    new = {"agent": "claude", "repo": "demo", "charge": "a" * 32, "works": True}
    body = new | {"client_id": "envio-0001", "text": "hola"}
    tid = web.post("/api/threads", json=body).raise_for_status().json()["id"]
    wait_idle(web, "/api", tid)
    (copy,) = (tmp_path / "work").iterdir()
    key = web.made["engine"].work.home(copy.name) / ".kband-key"
    assert key.read_text() == (web.homes["claude"] / ".kband-key").read_text()
    web.delete("/api/accounts/claude").raise_for_status()
    assert not key.exists() and not (web.homes["claude"] / ".kband-key").exists()


@pytest.mark.parametrize("name", NAMES)
def test_only_an_account_that_changes_when_it_is_renewed_comes_back(tmp_path, name):
    mine, own = account(tmp_path, name), tmp_path / "suya"
    own.mkdir()
    mine.home.mkdir(exist_ok=True)
    place = mine.agent.accounts[0]
    old, new = '{"access_token": "1"}', json.dumps({"access_token": "2"}, indent=2)
    chat_home.write(mine.home, place, old)
    chat_home.write(own, place, new, time.time_ns() * 2)
    mine.agent.agent(mine.folder, mine.home).share(own)
    # That of Antigravity is worth the same after renewing it.
    assert (mine.home / place).read_text() == (old if name == "agy" else new)


def test_a_new_account_is_that_of_the_copies_at_once(web, tmp_path, monkeypatch):
    monkeypatch.setattr(chat_work, "MIN_FREE", 1024**2)
    demo_repo(tmp_path)
    home = web.homes["claude"]
    claude_key(home, "sk-ant-x")
    body = {"agent": "claude", "repo": "demo", "charge": "a" * 32, "works": True}
    body |= {"client_id": "envio-0001", "text": "hola"}
    tid = web.post("/api/threads", json=body).raise_for_status().json()["id"]
    wait_idle(web, "/api", tid)
    (copy,) = (tmp_path / "work").iterdir()
    connecting = web.made["engine"].connecting
    assert not connecting("claude")
    web.post("/api/accounts/claude/login").raise_for_status()
    attempt(web, "claude", "waiting")
    assert connecting("claude") and not connecting("codex")
    web.post("/api/accounts/claude/code", json={"code": "bueno#1"}).raise_for_status()
    attempt(web, "claude", "done")
    assert not connecting("claude")
    place = INSTALLED["claude"].accounts[0]
    assert (copy / "home" / place).read_text() == (home / place).read_text()
    assert not (copy / "home/.kband-key").exists()


@pytest.mark.parametrize("name", NAMES)
def test_a_thread_about_no_repository_has_another_home(tmp_path, name):
    mine, own = account(tmp_path, name), tmp_path / "suya"
    own.mkdir()
    agent = mine.agent.agent(mine.folder, mine.home)
    alone = " ".join(agent.launch(tmp_path, own).argv).replace('", "', " ")
    assert f"--bind {own} /home/agent" in alone and f"--bind {mine.home} " not in alone
    assert f"--ro-bind {tmp_path} /repo" in alone
    if name == "agy":
        assert "command(*)" in (own / ".gemini/antigravity-cli/settings.json").read_text()


@pytest.mark.parametrize("name", NAMES)
def test_only_a_copy_can_be_written_and_the_rest_stays_closed(tmp_path, name):
    mine, copy = account(tmp_path, name), tmp_path / "copia"
    copy.mkdir()
    agent = mine.agent.agent(mine.folder, mine.home)
    own = tmp_path / "suya"
    own.mkdir()
    # Where the program of today has it. The mark of Antigravity goes too, and it is empty.
    place = mine.agent.accounts[1 if name == "agy" else 0]
    mine.home.mkdir(exist_ok=True)
    chat_home.write(mine.home, place, "la cuenta")
    if name == "agy":
        chat_home.write(mine.home, f"{place}-session", "")
    agent.share(own)
    assert name != "agy" or (own / f"{place}-session").read_text() == ""
    reads, works = " ".join(agent.launch(copy).argv), " ".join(agent.works(copy, own).argv)
    assert (own / place).read_text() == "la cuenta"
    if name == "claude":  # Its program goes inside of what is given to the translator.
        reads, works = (text.replace('", "', " ") for text in (reads, works))
    assert f"--ro-bind {copy} /repo" in reads and f"--bind {copy} /repo" not in reads
    assert f"--bind {copy} /repo" in works
    # Not even the same home: what it leaves there would run in other threads.
    assert f"--bind {own} /home/agent" in works and f"--bind {mine.home} " not in works
    assert f"--bind {mine.home} /home/agent" in reads
    assert "PYTHONDONTWRITEBYTECODE" in works and "PYTHONDONTWRITEBYTECODE" not in reads
    for text in (reads, works):
        assert "--share-net" not in text and "chat_net.py" in text
    if name == "agy":
        settings = ".gemini/antigravity-cli/settings.json"
        assert json.loads((own / settings).read_text()) == {}
        assert json.loads((mine.home / settings).read_text())["permissions"]["deny"]
    assert agent.working_mode == ("agent-full-access" if name == "codex" else "")


def test_nothing_is_the_factory_s(tmp_path):
    """Each agent has a home of its own, and nothing of it comes from the one of the server."""
    mine = {name: account(tmp_path, name) for name in NAMES}
    for name, each in mine.items():
        argv = each.agent.agent(each.folder, each.home).launch(tmp_path / "agents").argv
        text = " ".join(argv).replace("\\", "").replace('", "', " ")
        assert f"--bind {each.home} /home/agent" in text
        assert not any(str(other.home) in text for key, other in mine.items() if key != name)
        assert f"{Path.home()}/." not in text.replace(str(tmp_path), "")
    assert CLAUDE.accounts and ask
