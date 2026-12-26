"""An agent that changes code: in a copy, and nothing it leaves there is trusted (spec 57)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from support.chat import (
    FAST,
    ask,
    async_test,
    bodies,
    chat_world,
    demo_repo,
    git,
    idle,
    running_engine,
    until,
    wait_idle,
)

from compass_factory.adapters import chat_home, chat_work
from compass_factory.adapters.chat_work import Copies
from compass_factory.adapters.sqlite_chat_store import SqliteChatStore
from compass_factory.core.chat import Busy, CannotWork
from compass_factory.ports.chat import WorkError

pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bwrap")


NEW = "Esta copia es nueva"


@pytest.fixture(autouse=True)
def any_disk(monkeypatch):
    """Where the tests run there may be little room."""
    monkeypatch.setattr(chat_work, "MIN_FREE", 1024**2)


def works(engine, text: str, **more) -> str:
    return engine.open_thread("fake", "demo", uuid.uuid4().hex, text, works=True, **more)["id"]


def copy_of(engine, thread_id: str) -> Path:
    return engine.work.where(engine.store.thread(thread_id)["work"]["copy"])


def left(tmp_path: Path) -> list[str]:
    folder = tmp_path / "work"
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


# -- a thread that works -------------------------------------------------------------------------


@async_test
async def test_it_writes_in_a_copy_and_the_repository_stays_as_it_was(tmp_path):
    repo = demo_repo(tmp_path)
    (repo / "a-medias.txt").write_text("de otra persona")
    before = git(repo, "status", "--porcelain", "--branch")
    async with running_engine(tmp_path) as engine:
        tid = works(engine, "trabaja con ganas")
        await idle(engine, tid)
        assert bodies(engine.store.page(tid))[-1] == "Hecho."
        copy = copy_of(engine, tid)
        # What is there without a commit is not of this conversation.
        assert not (copy / "a-medias.txt").exists()
        patch = (await engine.changes(tid)).decode()
        assert "+print('con ganas')" in patch and "+con ganas" in patch
        assert "a-medias" not in patch
        # The same copy goes on in the next message.
        (copy / "nuevo.py").unlink()
        await ask(engine, tid, "eco 1 1")
        assert "nuevo.py" not in (await engine.changes(tid)).decode()
    assert git(repo, "status", "--porcelain", "--branch") == before
    assert git(repo, "branch", "--list", "--all").split() == [
        "*",
        "master",
        "remotes/origin/master",
    ]


@async_test
async def test_only_who_was_let_writes_and_is_granted_what_it_asks(tmp_path):
    demo_repo(tmp_path)
    async with running_engine(tmp_path) as engine:
        reads = engine.open_thread("fake", "demo", uuid.uuid4().hex, "trabaja")["id"]
        await idle(engine, reads)
        assert bodies(engine.store.page(reads))[-1] == "Solo leo."
        assert await engine.changes(reads) == b"" and not left(tmp_path)
        assert "respuesta: no" in bodies(await ask(engine, reads, "permiso"))[-1]

        told = (
            [json.loads(x) for x in (tmp_path / "options.jsonl").read_text().splitlines()]
            if (tmp_path / "options.jsonl").exists()
            else []
        )
        assert ["mode", "auto"] not in told
        # And from now on it may, without losing the thread.
        thread = await engine.let_work(reads)
        assert thread["work"] is not None and not thread["work"]["copy"]
        assert "respuesta: si" in bodies(await ask(engine, reads, "permiso"))[-1]
        items = await ask(engine, reads, "recuerda")
        assert "trabaja" in bodies(items)[-1] and "copia" in bodies(items)[-1]
        assert bodies(await ask(engine, reads, "trabaja ya"))[-1] == "Hecho."
        told = [json.loads(x) for x in (tmp_path / "options.jsonl").read_text().splitlines()]
        assert ["mode", "auto"] in told
        tool = next(i for i in reversed(items) if i["kind"] == "tool")
        assert "denied" not in tool["data"]


@async_test
async def test_an_agent_that_only_reads_cannot_be_let(tmp_path):
    demo_repo(tmp_path)
    async with running_engine(tmp_path) as engine:
        engine.agents["fake"] = replace(engine.agents["fake"], works=None)
        tid = engine.open_thread("fake", "demo", uuid.uuid4().hex, "hola")["id"]
        await idle(engine, tid)
        with pytest.raises(CannotWork):
            await engine.let_work(tid)
        # Nor does a thread of before get more than it has.
        stuck = works(engine, "trabaja")
        await idle(engine, stuck)
        end = engine.store.page(stuck)[-1]
        assert end["status"] == "failed" and "no puede cambiar código" in end["data"]["detail"]


@async_test
async def test_discarding_starts_from_what_the_repository_has_now(tmp_path):
    repo = demo_repo(tmp_path)
    async with running_engine(tmp_path) as engine:
        tid = works(engine, "trabaja uno")
        await idle(engine, tid)
        first = copy_of(engine, tid)
        git(repo, "commit", "-q", "--allow-empty", "-m", "Segundo")
        thread = await engine.discard(tid)
        assert not thread["work"]["copy"] and not first.parent.exists()
        assert await engine.changes(tid) == b""
        items = await ask(engine, tid, "recuerda")
        # It is told that what it did is not there, and only once.
        assert bodies(items)[-1].count(NEW) == 1
        again = await ask(engine, tid, "recuerda")
        assert bodies(again)[-1].count(NEW) == 1
        assert bodies(again)[-1].count("tu carpeta es una copia") == 2  # Once for each copy.
        # What is proposed late, of a copy that is no longer there, is not of this one.
        engine.delivered(tid, first.parent.name, "https://github.com/a/b/pull/1")
        assert engine.store.thread(tid)["work"]["pr"] == ""
        assert copy_of(engine, tid) != first
        assert engine.store.thread(tid)["work"]["base"] == git(repo, "rev-parse", "HEAD")
        assert len(left(tmp_path)) == 1


@async_test
async def test_nothing_is_done_to_a_copy_in_use(tmp_path):
    demo_repo(tmp_path)
    async with running_engine(tmp_path) as engine:
        tid = works(engine, "cuelga")
        reads = engine.open_thread("fake", "demo", uuid.uuid4().hex, "cuelga")["id"]
        await asyncio.sleep(0.3)
        for asked in (engine.changes(tid), engine.discard(tid), engine.let_work(reads)):
            with pytest.raises(Busy):
                await asked
        engine.cancel(tid)
        engine.cancel(reads)
        await idle(engine, tid)
        await idle(engine, reads)


@async_test
async def test_a_copy_lives_as_long_as_its_thread(tmp_path):
    demo_repo(tmp_path)
    async with running_engine(tmp_path) as engine:
        tid, other = works(engine, "trabaja"), works(engine, "trabaja")
        await idle(engine, tid)
        await idle(engine, other)
        await engine.delete(other)
        assert left(tmp_path) == [engine.store.thread(tid)["work"]["copy"]]
        engine.store.update_thread(tid, status="idle")
    (tmp_path / "work" / ("0" * 32)).mkdir()  # One that was being made when the power went.
    async with running_engine(tmp_path) as engine:
        await until(lambda: left(tmp_path) == [engine.store.thread(tid)["work"]["copy"]])
        assert "nuevo.py" in (await engine.changes(tid)).decode()
        # If somebody takes it away, it is said, and the thread goes on with another one.
        shutil.rmtree(tmp_path / "work")
        with pytest.raises(WorkError, match="ya no existe"):
            await engine.changes(tid)
        assert bodies(await ask(engine, tid, "trabaja otra vez"))[-1] == "Hecho."


@async_test
async def test_without_room_nothing_starts_and_what_runs_stops(tmp_path, monkeypatch):
    demo_repo(tmp_path)
    async with running_engine(tmp_path) as engine:
        tid = works(engine, "trabaja")
        await idle(engine, tid)
        monkeypatch.setattr(chat_work, "MIN_FREE", 1 << 60)
        full = works(engine, "no te pierdas")
        await idle(engine, full)
        end = engine.store.page(full)[-1]
        assert end["status"] == "failed" and "No queda sitio" in end["data"]["detail"]
        end = (await ask(engine, tid, "cuelga"))[-1]
        assert end["data"]["reason"] == "no_room"
        # The changes are read all the same: that is how room is made.
        assert await engine.changes(tid)
        monkeypatch.setattr(chat_work, "MIN_FREE", 1024**2)
        assert "no te pierdas" in bodies(await ask(engine, full, "recuerda"))[-1]
        assert len(left(tmp_path)) == 2


@async_test
async def test_it_has_more_time_than_a_conversation(tmp_path):
    demo_repo(tmp_path)
    long = replace(FAST, work_silence=30, work_timeout=2)
    for limit, reason in (("silence_timeout", "silent"), ("turn_timeout", "too_long")):
        async with running_engine(tmp_path, replace(long, **{limit: 0.2})) as engine:
            reads = engine.open_thread("fake", "demo", uuid.uuid4().hex, "cuelga")["id"]
            tid = works(engine, "cuelga")
            await idle(engine, reads)
            end = engine.store.page(reads)[-1]["data"]
            assert end["reason"] == reason and end["secs"] < 1.9
            assert engine.store.thread(tid)["status"] == "running"
            await idle(engine, tid)
            assert engine.store.page(tid)[-1]["data"]["reason"] == "too_long"


@async_test
async def test_nothing_goes_on_in_the_copy_after_the_answer(tmp_path):
    demo_repo(tmp_path)
    async with running_engine(tmp_path) as engine:
        tid = works(engine, "trabaja y deja algo en marcha")
        await idle(engine, tid)
        left = copy_of(engine, tid) / "sigue.txt"
        said = left.read_text()
        await asyncio.sleep(0.3)
        assert left.read_text() == said
        # And it knows what it was talking about in the next one.
        assert "algo en marcha" in bodies(await ask(engine, tid, "recuerda"))[-1]
        # One that only reads goes on being there.
        reads = engine.open_thread("fake", "demo", uuid.uuid4().hex, "hola")["id"]
        await idle(engine, reads)
        assert list(engine._sessions) == [reads]


@async_test
async def test_an_account_is_the_same_in_every_copy(tmp_path):
    demo_repo(tmp_path)
    kept = tmp_path / "home"
    kept.mkdir()
    async with running_engine(tmp_path) as engine:
        fake = engine.agents["fake"]
        engine.agents["fake"] = replace(
            fake, share=lambda own: chat_home.share(kept, own, ".c/cuenta")
        )
        chat_home.write(kept, ".c/cuenta", '{"vez": 1}')
        tid, other = works(engine, "trabaja"), works(engine, "trabaja")
        await idle(engine, tid)
        await idle(engine, other)
        engine.share_account("fake")
        homes = [
            engine.work.home(engine.store.thread(t)["work"]["copy"]) / ".c/cuenta"
            for t in (tid, other)
        ]
        assert [h.read_text() for h in homes] == ['{"vez": 1}'] * 2
        # Its program renews it in the copy, and the one of before is worth nothing any more.
        chat_home.write(homes[0].parent.parent, ".c/cuenta", '{"vez": 2}')
        await ask(engine, tid, "trabaja más")
        assert (kept / ".c/cuenta").read_text() == '{"vez": 2}'
        engine.share_account("fake")
        assert homes[1].read_text() == '{"vez": 2}'
        # Without an account there is none in any place.
        (kept / ".c/cuenta").unlink()
        engine.share_account("fake")
        assert not any(h.exists() for h in homes) and not (kept / ".c/cuenta").exists()


def test_the_account_that_the_person_connects_wins(tmp_path):
    home, own, place = tmp_path / "home", tmp_path / "own", ".c/cuenta"
    home.mkdir()
    own.mkdir()
    chat_home.write(home, place, "la primera")
    # As if it was from tomorrow.
    chat_home.write(own, place, "de la copia", time.time_ns() + 10**15)
    chat_home.share(home, own, place)
    assert (home / place).read_text() == "de la copia"
    time.sleep(0.05)
    chat_home.write(home, place, "la nueva")
    chat_home.share(home, own, place)
    assert (home / place).read_text() == (own / place).read_text() == "la nueva"
    # An empty one is what a program leaves when it is not accepted: it is not brought back.
    chat_home.write(own, place, "{}", time.time_ns() + 10**9)
    chat_home.share(home, own, place)
    assert (home / place).read_text() == (own / place).read_text() == "la nueva"
    # Nor what is not a small file of its own.
    for bad in ("link", "pipe", "big"):
        (own / place).unlink()
        time.sleep(0.05)  # Newer without any doubt.
        if bad == "link":
            (tmp_path / "ajena").write_text("ajena")
            (own / place).symlink_to(tmp_path / "ajena")
        elif bad == "pipe":
            os.mkfifo(own / place)
        else:
            with open(own / place, "w") as file:
                file.truncate(1 << 40)
        chat_home.share(home, own, place)
        assert (home / place).read_text() == (own / place).read_text() == "la nueva"
        assert not (own / place).is_symlink()


def test_a_base_of_before_gets_the_column(tmp_path):
    store = SqliteChatStore(tmp_path / "chat.db")
    tid = store.create_thread("fake", "demo", "Antes")["id"]
    store.close()
    with closing(sqlite3.connect(tmp_path / "chat.db")) as db:
        db.execute("ALTER TABLE threads DROP COLUMN work")
        db.commit()
    store = SqliteChatStore(tmp_path / "chat.db")
    assert store.thread(tid)["work"] is None
    store.close()


# -- what an agent may leave in its copy ----------------------------------------------------------


@async_test
async def test_reading_the_changes_runs_nothing_of_the_copy(tmp_path):
    repo, copies = demo_repo(tmp_path), Copies(tmp_path / "work")
    copy, base = await copies.make(repo)
    place, trap = copies.where(copy), tmp_path / "trampa"
    run = f"touch {trap}; touch /work/trampa; echo SECRETO"
    for name in ("core.fsmonitor", "filter.x.clean", "diff.x.textconv", "diff.external"):
        git(place, "config", name, run)
    git(place, "config", "core.worktree", str(tmp_path))
    git(place, "config", "core.hooksPath", str(place / "hooks"))
    (place / "hooks").mkdir()
    (place / "hooks/post-index-change").write_text(f"#!/bin/sh\n{run}\n")
    (place / "hooks/post-index-change").chmod(0o755)
    (place / ".gitattributes").write_text("* filter=x diff=x\n")
    (place / "README.md").write_text("otra cosa\n")
    patch = (await copies.changes(copy, base)).decode()
    assert "+otra cosa" in patch and "SECRETO" not in patch.replace(run, "")
    assert not trap.exists() and not (place / "trampa").exists()


@async_test
async def test_every_change_is_seen_however_it_is_hidden(tmp_path):
    repo, copies = demo_repo(tmp_path), Copies(tmp_path / "work")
    (tmp_path / "secreto").write_text("SECRETO")
    copy, base = await copies.make(repo)
    place = copies.where(copy)
    # Already in a commit, or marked for git not to look at it.
    (place / "commit.txt").write_text("en un commit\n")
    git(place, "add", ".")
    git(place, "commit", "-q", "-m", "x")
    (place / "README.md").write_text("callado\n")
    git(place, "update-index", "--assume-unchanged", "README.md")
    (place / ".git/info/exclude").write_text("*\n")
    # Another repository inside, one with a file in the place of its folder, and links.
    for name in ("dentro", "enlazado"):
        (place / name).mkdir()
        (place / name / "malo.py").write_text(f"{name} = 1\n")
    git(place / "dentro", "init", "-q")
    (place / "enlazado/.git").write_text(f"gitdir: {tmp_path}\n")
    (place / "atajo").symlink_to(tmp_path / "secreto")
    (place / "con espacio.bin").write_bytes(bytes(range(256)))
    (place / "ignorado").mkdir()
    (place / "ignorado/x").write_text("no hace falta")
    # The copy says that its code is not to be shown.
    (place / ".gitattributes").write_text("* -diff\n*.py binary\n")
    (place / "año.txt").write_text("ñ\n")
    patch = await copies.changes(copy, base)
    text = patch.decode()
    assert "diff --git a/año.txt b/año.txt" in text
    for line in ("+en un commit", "+callado", "+dentro = 1", "+enlazado = 1", "con espacio.bin"):
        assert line in text
    assert "SECRETO" not in text and "ignorado" not in text and "Subproject" not in text
    # And it is exactly what will be proposed.
    clean = tmp_path / "limpio"
    git(tmp_path, "clone", "-q", str(repo), str(clean))
    subprocess.run(["git", "-C", str(clean), "apply", "-"], input=patch, check=True)
    assert (clean / "con espacio.bin").read_bytes() == bytes(range(256))
    assert os.readlink(clean / "atajo") == str(tmp_path / "secreto")


@async_test
async def test_a_copy_without_its_git_or_with_too_much_is_said(tmp_path, monkeypatch):
    repo, copies = demo_repo(tmp_path), Copies(tmp_path / "work")
    copy, base = await copies.make(repo)
    place = copies.where(copy)
    shutil.rmtree(place / ".git")
    (place / "README.md").unlink()
    assert b"deleted file" in await copies.changes(copy, base)
    with pytest.raises(WorkError, match="No se han podido leer"):
        await copies.changes(copy, "0" * 40)
    monkeypatch.setattr(chat_work, "MAX_PATCH", 2000)
    (place / "grande.txt").write_text("línea\n" * 5000)
    with pytest.raises(WorkError, match="demasiados cambios"):
        await copies.changes(copy, base)
    (place / "grande.txt").unlink()
    os.mkfifo(place / "tubo")  # Nobody writes in it: whoever reads it waits for ever.
    async with asyncio.timeout(20):
        assert b"tubo" not in await copies.changes(copy, base)
    (place / "cerrado").mkdir()
    (place / "cerrado/x").write_text("x")
    (place / "cerrado").chmod(0)
    with pytest.raises(
        WorkError, match="cerrado"
    ):  # Rather than leaving something out without a word.
        await copies.changes(copy, base)
    await copies.drop(copy)
    assert left(tmp_path) == []


@async_test
async def test_names_that_cannot_be_written_and_too_many_repositories_are_said(tmp_path):
    repo, copies = demo_repo(tmp_path), Copies(tmp_path / "work")
    copy, base = await copies.make(repo)
    place = os.fsencode(copies.where(copy))
    os.mkdir(place + b"/ra\xffro")
    with open(place + b"/ra\xffro/x.txt", "w") as file:
        file.write("se ve\n")
    assert b"+se ve" in await copies.changes(copy, base)
    os.mkdir(place + b"/ra\xffro/.git")
    assert b"+se ve" in await copies.changes(copy, base)
    os.chmod(place + b"/ra\xffro", 0)
    with pytest.raises(WorkError) as said:
        await copies.changes(copy, base)
    assert "ra?ro" in str(said.value).encode().decode()
    os.chmod(place + b"/ra\xffro", 0o700)
    for number in range(chat_work._MOST_INNER):
        (copies.where(copy) / f"d{number}/.git").mkdir(parents=True)
    with pytest.raises(WorkError, match="demasiados repositorios"):
        await copies.changes(copy, base)


@async_test
async def test_what_is_written_in_a_module_is_said(tmp_path):
    repo, copies = demo_repo(tmp_path), Copies(tmp_path / "work")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},libs/módulo")
    git(repo, "commit", "-q", "-m", "módulo")
    copy, base = await copies.make(repo)
    place = copies.where(copy)
    (place / "README.md").write_text("otra cosa\n")
    assert b"+otra cosa" in await copies.changes(copy, base)
    (place / "libs/módulo/.oculto").write_text("x")
    with pytest.raises(WorkError, match="«libs/módulo» es un submódulo"):
        await copies.changes(copy, base)


@async_test
async def test_a_copy_as_deep_as_it_may_be_is_deleted(tmp_path):
    repo, copies = demo_repo(tmp_path), Copies(tmp_path / "work")
    copy, _ = await copies.make(repo)
    deep = "import os\nfor _ in range(3000):\n    os.mkdir('d')\n    os.chdir('d')"
    subprocess.run([sys.executable, "-c", deep], cwd=copies.where(copy), check=True)
    await copies.drop(copy)
    assert left(tmp_path) == [] == copies.others([])


@async_test
async def test_what_takes_long_to_be_deleted_does_not_stop_the_start(tmp_path, monkeypatch):
    demo_repo(tmp_path)
    (tmp_path / "work" / ("0" * 32)).mkdir(parents=True)
    done, real = asyncio.Event(), Copies.drop

    async def slow(self, copy):
        await done.wait()
        await real(self, copy)

    monkeypatch.setattr(Copies, "drop", slow)
    monkeypatch.setattr("compass_factory.core.chat._DROP_WAIT", 0.05)
    async with asyncio.timeout(10), running_engine(tmp_path) as engine:
        tid = works(engine, "trabaja")
        await idle(engine, tid)
        await engine.discard(tid)  # Nor whoever asks for it.
        assert len(left(tmp_path)) == 2
        done.set()
        await until(lambda: left(tmp_path) == [])


@async_test
async def test_dropping_a_copy_touches_nothing_outside(tmp_path):
    repo, copies = demo_repo(tmp_path), Copies(tmp_path / "work")
    outside = tmp_path / "fuera"
    outside.mkdir()
    (outside / "mío").write_text("sigue")
    outside.chmod(0o500)
    copy, _ = await copies.make(repo)
    (copies.where(copy) / "enlace").symlink_to(outside)
    (copies.where(copy) / "cerrado").mkdir()
    (copies.where(copy) / "cerrado/enlace").symlink_to(outside / "mío")
    (copies.where(copy) / "cerrado/carpeta").symlink_to(outside)
    (copies.where(copy) / "cerrado").chmod(0o500)
    await copies.drop(copy)
    assert left(tmp_path) == []
    assert (outside / "mío").read_text() == "sigue" and outside.stat().st_mode & 0o777 == 0o500


@async_test
async def test_a_copy_does_not_share_anything_with_the_repository(tmp_path):
    repo, copies = demo_repo(tmp_path), Copies(tmp_path / "work")
    git(repo, "remote", "set-url", "origin", "https://github.com/alguien/demo.git")
    copy, _ = await copies.make(repo)
    place = copies.where(copy)
    ours = {p.stat().st_ino for p in (repo / ".git").rglob("*") if p.is_file()}
    assert not ours & {p.stat().st_ino for p in place.parent.rglob("*") if p.is_file()}
    assert not list(place.parent.rglob("alternates"))
    assert git(place, "remote", "get-url", "origin") == "https://github.com/alguien/demo.git"
    empty = tmp_path / "vacio"
    git(tmp_path, "init", "-q", str(empty))
    with pytest.raises(WorkError, match="preparar la copia"):
        await copies.make(empty)
    assert left(tmp_path) == [copy]


# -- through kband ---------------------------------------------------------------------------------


def test_through_kband_only_what_the_page_needs_is_told(tmp_path, monkeypatch):
    demo_repo(tmp_path)
    with chat_world(tmp_path, monkeypatch) as world:
        http, prefix = world.http, "/api/chat"
        body = {"agent": "fake", "repo": "demo", "text": "trabaja mucho", "works": True}
        made = http.post(f"{prefix}/threads", json=body | {"client_id": uuid.uuid4().hex}).json()
        place = f"{prefix}/threads/{made['id']}"
        thread = wait_idle(http, prefix, made["id"])["thread"]
        assert thread["work"] == {"copy": True, "pr": ""}
        with closing(sqlite3.connect(tmp_path / "chat.db")) as db:
            inside = json.loads(db.execute("SELECT work FROM threads").fetchone()[0])
        told = http.get(place).text
        assert inside["copy"] not in told and inside["base"] not in told
        found = http.get(f"{place}/changes").json()
        assert found["mark"] == hashlib.sha256(found["patch"].encode()).hexdigest()
        assert "+print('mucho')" in found["patch"]
        # That is only between the two services.
        assert http.get(f"{place}/patch").status_code == 404
        said = {"copy_id": "0" * 32, "url": "https://malo.example"}
        assert http.post(f"{place}/delivered", json=said).status_code == 404
        gone = http.delete(f"{place}/work").json()
        assert gone["work"] == {"copy": False, "pr": ""}
        assert http.get(f"{place}/changes").json() == {"patch": "", "mark": ""}

        reads = http.post(
            f"{prefix}/threads", json=body | {"client_id": uuid.uuid4().hex, "works": False}
        ).json()
        assert wait_idle(http, prefix, reads["id"])["thread"]["work"] is None
        place = f"{prefix}/threads/{reads['id']}"
        assert http.get(f"{place}/changes").status_code in (404, 409)
        assert http.patch(place, json={"works": False}).status_code == 422
        fake = world.engine.agents["fake"]
        world.engine.agents["fake"] = replace(fake, works=None)
        refused = http.post(f"{prefix}/threads", json=body | {"client_id": uuid.uuid4().hex})
        assert refused.status_code in (409, 422)
        assert http.patch(place, json={"works": True}).status_code in (409, 422)
        world.engine.agents["fake"] = fake
        assert http.patch(place, json={"works": True}).json()["work"] == {"copy": False, "pr": ""}
