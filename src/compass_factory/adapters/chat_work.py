"""The copy of a repository in which an agent can write: one for each thread that is allowed to.

What an agent has touched is never trusted. Its copy has nothing in common with the repository it
comes from, and what has changed in it is worked out inside of a jail without network: git obeys
the settings it finds in a folder, and some of them run programs.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import stat
import tempfile
import uuid
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

from compass_factory.adapters.chat_agents import sealed
from compass_factory.ports.chat import WorkError

MAX_PATCH = 2 * 1024 * 1024
# The factory works on the same disk: the chat stops long before it is full.
MIN_FREE = 2 * 1024**3
_CLONE_TIMEOUT = 180
_CHANGES_TIMEOUT = 60
_GIT_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_TERMINAL_PROMPT": "0",
    "LANG": "C.UTF-8",
}
# Arguments: the commit it began at. /work is the copy, /base what it began with, and /out an
# empty folder. What it writes is bounded: a file may say that it is of any size.
_CHANGES = """
set -e
ulimit -f 1048576
git init -q --bare /out/git
echo /base/objects > /out/git/objects/info/alternates
work() { git --git-dir=/out/git --work-tree=/work -c core.bare=false "$@"; }
cd /work
work read-tree "$1"
work add -A .
work diff --cached --binary --no-color --no-ext-diff --no-textconv -M "$1"
"""


class Copies:
    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def where(self, copy: str) -> Path:
        return self._folder / copy / "repo"

    def room(self) -> bool:
        place = self._folder if self._folder.exists() else self._folder.parent
        return shutil.disk_usage(place).free > MIN_FREE

    async def make(self, repo: Path) -> tuple[str, str]:
        """A new copy of what the repository has now: its name and the commit it starts from."""
        if not self.room():
            raise WorkError(
                "No queda sitio en el servidor para otra copia. Descarta los cambios de otro hilo."
            )
        copy = uuid.uuid4().hex
        place = self.where(copy)
        place.parent.mkdir(parents=True, mode=0o700)
        try:
            # As if it came from another machine: whoever writes in a linked file writes in both.
            # What it began with is kept apart, for what the agent does not touch to be compared.
            origin, start = repo.resolve().as_uri(), str(place.parent / "start")
            await _git("init", "-q", "--bare", start)
            await _git("-C", start, "fetch", "-q", "--depth=1", origin, "HEAD")
            base = (await _git("-C", start, "rev-parse", "FETCH_HEAD^{commit}")).strip()
            url = await _git("-C", str(repo), "config", "--default", "", "remote.origin.url")
            await _git("clone", "-q", "--no-checkout", origin, str(place))
            here = ("-C", str(place))
            await _git(*here, "checkout", "-q", "-B", "kband", base)
            await _git(*here, "remote", "set-url", "origin", url.strip() or "none")
            await _git(*here, "config", "user.name", "kband")
            await _git(*here, "config", "user.email", "kband@localhost")
        except BaseException:
            await self.drop(copy)
            raise
        return copy, base

    async def changes(self, copy: str, base: str) -> bytes:
        """Everything that is different from the beginning, for ``git apply``."""
        place = self.where(copy)
        if not place.is_dir():
            raise WorkError("La copia de este hilo ya no existe. Descártala para empezar otra.")
        with tempfile.TemporaryDirectory(dir=self._folder, prefix=".out-") as out:
            argv = sealed(
                ["/bin/sh", "-c", _CHANGES, "sh", base],
                {"/work": place, "/base": place.parent / "start"},
                {"/out": Path(out)},
                await asyncio.to_thread(_inner, place),
            )
            code, patch = await _run(argv, _CHANGES_TIMEOUT, MAX_PATCH)
        if len(patch) > MAX_PATCH:
            raise WorkError(
                "Hay demasiados cambios para revisarlos aquí. Pide al agente que quite lo que"
                " sobre, como dependencias instaladas o archivos generados."
            )
        if code:
            raise WorkError("No se han podido leer los cambios de la copia.")
        return patch

    async def drop(self, copy: str) -> None:
        await asyncio.to_thread(_erase, self._folder / copy)

    async def keep_only(self, copies: Collection[str]) -> None:
        """At the start: a copy whose thread is gone, or that was not finished."""
        if self._folder.is_dir():
            for left in [p.name for p in self._folder.iterdir() if p.name not in copies]:
                await self.drop(left)


async def _git(*args: str) -> str:
    argv = [shutil.which("git") or "git", *args]
    code, output = await _run(argv, _CLONE_TIMEOUT, 1024 * 1024)
    if code:
        raise WorkError("No se ha podido preparar la copia del repositorio.")
    return output.decode(errors="replace")


async def _run(argv: list[str], timeout: float, most: int) -> tuple[int | None, bytes]:
    """Its code and what it said, up to one byte more than ``most``."""
    process = await asyncio.create_subprocess_exec(
        *argv,
        env=_GIT_ENV | {"PATH": os.environ.get("PATH", os.defpath)},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    assert process.stdout
    said = bytearray()
    try:
        async with asyncio.timeout(timeout):
            while len(said) <= most and (read := await process.stdout.read(65536)):
                said += read
            if len(said) <= most:
                await process.wait()
    except TimeoutError as exc:
        raise WorkError("La copia tarda demasiado en responder. Inténtalo otra vez.") from exc
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, 9)
        await process.wait()
    return process.returncode, bytes(said[: most + 1])


def _inner(place: Path) -> list[str]:
    """Repositories inside of the copy. Git would take them for one thing, and hide what is new."""

    def closed(problem: OSError) -> None:
        # Git would leave it out without a word, and it could not be seen.
        name = os.path.relpath(problem.filename, place)
        raise WorkError(f"No se puede leer «{name}» en la copia. Pide al agente que lo quite.")

    found = []
    for folder, folders, files in os.walk(place, onerror=closed):
        if ".git" in (*folders, *files) and Path(folder) != place:
            found.append(f"/work/{(Path(folder) / '.git').relative_to(place)}")
        folders[:] = [name for name in folders if name != ".git"]
    return found


def _erase(folder: Path) -> None:
    """Whatever its permissions: they were set by whoever wrote in it. No link is followed."""

    def again(remove: Callable[..., Any], path: str, _: BaseException) -> None:
        for place in (os.path.dirname(path), path):
            with contextlib.suppress(OSError):
                if stat.S_ISDIR(os.lstat(place).st_mode):
                    os.chmod(place, 0o700)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            with contextlib.suppress(OSError):
                os.unlink(path)

    if folder.exists():
        shutil.rmtree(folder, onexc=again)
