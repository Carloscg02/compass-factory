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
import tempfile
import uuid
from collections.abc import Collection
from pathlib import Path

from compass_factory.adapters.chat_agents import sealed
from compass_factory.ports.chat import WorkError

MAX_PATCH = 2 * 1024 * 1024
# The factory works on the same disk: the chat stops long before it is full.
MIN_FREE = 2 * 1024**3
_CLONE_TIMEOUT = 180
# Below what kband waits for an answer.
_CHANGES_TIMEOUT = 35
_ERASE_TIMEOUT = 1800
# More repositories than this inside of a copy are not something to review.
_MOST_INNER = 200
_GONE = ".gone-"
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
# It goes before what the copy says of its own files, which could be that they are not shown.
mkdir -p /out/git/info
echo '* !diff' > /out/git/info/attributes
work() { git --git-dir=/out/git --work-tree=/work -c core.bare=false -c core.quotePath=false "$@"; }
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

    def home(self, copy: str) -> Path:
        """The home of who works there. Nothing that is left in it reaches another thread."""
        return self._folder / copy / "home"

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
        self.home(copy).mkdir(mode=0o700)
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
        await self._refuse_modules(place, base)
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

    async def _refuse_modules(self, place: Path, base: str) -> None:
        """What is written in the folder of a module is not a change of this repository."""
        argv = ["git", "-C", str(place.parent / "start"), "ls-tree", "-rz", base]
        code, output = await _run(argv, _CHANGES_TIMEOUT, 64 * 1024 * 1024)
        if code:
            raise WorkError("No se han podido leer los cambios de la copia.")
        listed = os.fsdecode(output)
        for entry in listed.split("\0"):
            path = entry.partition("\t")[2]
            if entry.startswith("160000 ") and any((place / path).glob("*")):
                raise WorkError(
                    f"«{_shown(path)}» es un submódulo y sus cambios no se pueden proponer desde"
                    " aquí. Pide al agente que lo vacíe."
                )

    async def drop(self, copy: str) -> None:
        """It stops being there at once; deleting what it had may take longer."""
        place = self._folder / copy
        if not copy.startswith(_GONE):
            with contextlib.suppress(FileNotFoundError):
                place = place.rename(self._folder / f"{_GONE}{copy}")
        if not place.is_dir():
            return
        # Whatever the permissions that were set by whoever wrote in it. No link is followed.
        for command in (["chmod", "-R", "u+rwX"], ["rm", "-rf"]):
            await _run([*command, "--", str(place)], _ERASE_TIMEOUT, 1024)
        if place.exists():
            raise WorkError(f"{place} could not be deleted")

    def others(self, copies: Collection[str]) -> list[str]:
        """Those whose thread is gone, or that were not finished."""
        if not self._folder.is_dir():
            return []
        return [place.name for place in self._folder.iterdir() if place.name not in copies]


async def _git(*args: str) -> str:
    argv = [shutil.which("git") or "git", *args]
    code, output = await _run(argv, _CLONE_TIMEOUT, 64 * 1024 * 1024)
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


def _shown(name: str) -> str:
    """A name that somebody else chose, for a person to read."""
    clean = name.encode(errors="replace").decode()
    return clean if len(clean) <= 120 else f"{clean[:120]}…"


def _inner(place: Path) -> list[str]:
    """Repositories inside of the copy. Git would take them for one thing, and hide what is new."""

    def closed(problem: OSError) -> None:
        # Git would leave it out without a word, and it could not be seen.
        name = _shown(os.path.relpath(problem.filename, place))
        raise WorkError(f"No se puede leer «{name}» en la copia. Pide al agente que lo quite.")

    found = []
    for folder, folders, files in os.walk(place, onerror=closed):
        if ".git" in (*folders, *files) and Path(folder) != place:
            found.append(f"/work/{(Path(folder) / '.git').relative_to(place)}")
            if len(found) > _MOST_INNER:
                raise WorkError("Hay demasiados repositorios dentro de la copia para revisarla.")
        folders[:] = [name for name in folders if name != ".git"]
    return found
