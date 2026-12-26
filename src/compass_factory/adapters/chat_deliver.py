"""From the changes of a chat to a pull request, when the person accepts them.

The chat service has no way to publish anything. kband takes the changes that the person has just
read, exactly those, and puts them in a branch of its own repository without writing any file:
nothing of what comes from an agent is run nor opened here. It never merges.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import logging
import os
import re
import subprocess
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from compass_factory.adapters.chat_proxy import ChatLink, ask_service
from compass_factory.adapters.chat_state import ThreadId
from compass_factory.adapters.gh_pr_delivery import GhPrDelivery
from compass_factory.core.models import DeliveryConfig
from compass_factory.ports.pr_delivery import PrDeliveryError

log = logging.getLogger(__name__)

_TIMEOUT = 120
_COMMIT = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
_START = "refs/kband/chat-start"
_BRANCH = "refs/kband/chat-branch"
_WHO = {
    f"GIT_{role}_{what}": value
    for role in ("AUTHOR", "COMMITTER")
    for what, value in (("NAME", "kband"), ("EMAIL", "kband@localhost"))
}


class _Accepted(BaseModel):
    # Of the changes that were on the screen.
    mark: str = Field(pattern=r"^[0-9a-f]{64}$")
    title: str = Field(min_length=1, max_length=200)


class Refused(Exception):
    """It cannot be proposed. It says why, for the person."""


def _git(repo: Path, *args: str, given: bytes | None = None, index: str = "") -> str:
    return _raw(repo, *args, given=given, index=index).decode(errors="replace").strip()


def _raw(repo: Path, *args: str, given: bytes | None = None, index: str = "") -> bytes:
    env = os.environ | _WHO | {"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8"}
    if index:
        env["GIT_INDEX_FILE"] = index
    try:
        done = subprocess.run(
            ["git", "-C", str(repo), *args],
            input=given or b"",
            capture_output=True,
            timeout=_TIMEOUT,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise Refused("GitHub tarda demasiado en responder. Inténtalo otra vez.") from exc
    if done.returncode:
        log.warning("git %s: %s", args[0], done.stderr.decode(errors="replace")[-500:])
        raise Refused(f"kband no ha podido preparar los cambios (git {args[0]}).")
    return done.stdout


def _tree(repo: Path, base: str, patch: bytes) -> str:
    """What the repository would be with those changes, written only in git."""
    with tempfile.TemporaryDirectory() as folder:
        index = f"{folder}/index"
        _git(repo, "read-tree", base, index=index)
        _git(repo, "apply", "--cached", "--whitespace=nowarn", "-", given=patch, index=index)
        entries = _git(repo, "ls-files", "--stage", index=index)
        if any(line.startswith("160000") for line in entries.splitlines()):
            before = _git(repo, "ls-tree", "-r", base)
            if entries.count("\n160000 ") != before.count("\n160000 "):
                raise Refused("Los cambios incluyen otro repositorio dentro de este.")
        return _git(repo, "write-tree", index=index)


def propose(repo: Path, branch: str, base: str, patch: bytes, title: str, body: str) -> str:
    """The address of the pull request with those changes. The same branch is brought up to date."""
    if not _COMMIT.fullmatch(base):
        raise Refused("La copia no dice de qué versión parte.")
    if not patch:
        raise Refused("No hay cambios que proponer.")
    try:
        main = _main(repo, base)
        known = GhPrDelivery(timeout_sec=_TIMEOUT).state(repo, branch)
        if known and known[1] != "OPEN":
            raise Refused("El PR de esta copia ya está cerrado. Descarta la copia para seguir.")
        _commit(repo, branch, base, patch, title)
        return (
            GhPrDelivery(timeout_sec=_TIMEOUT)
            .deliver_pr(
                worktree_path=repo,
                branch_name=branch,
                title=title,
                body=body,
                delivery_config=DeliveryConfig(enabled=True, base_branch=main),
                draft=False,
                auto_merge=False,
            )
            .pr_url
        )
    finally:
        # Nothing of this is left among the branches of the factory.
        refs = (_START, _BRANCH, f"refs/remotes/origin/{branch}")
        for command in [("branch", "-q", "-D", branch), *(("update-ref", "-d", r) for r in refs)]:
            with contextlib.suppress(Refused):
                _git(repo, *command)


def _main(repo: Path, base: str) -> str:
    """The main branch in GitHub, which has to have the commit where the copy began."""
    head = _git(repo, "ls-remote", "--symref", "origin", "HEAD")
    main = re.match(r"ref: refs/heads/(\S+)\tHEAD", head)
    if not main:
        raise Refused("El repositorio no tiene una rama principal en GitHub.")
    _git(repo, "fetch", "-q", "--no-tags", "origin", f"+refs/heads/{main[1]}:{_START}")
    try:
        # Only from what is already published: never from work that is only in this server.
        _git(repo, "merge-base", "--is-ancestor", base, _START)
    except Refused as exc:
        raise Refused(
            "La copia parte de una versión que no está en la rama principal. Descártala y empieza"
            " otra."
        ) from exc
    return main[1]


def _commit(repo: Path, branch: str, base: str, patch: bytes, title: str) -> None:
    """The branch with those changes, on top of whatever it has in GitHub.

    Each proposal is a commit with exactly what the copy has, after the one of the proposal before.
    When others have added something in between, it is joined to that with another commit.
    """
    ours = f"Kband-Chat: {branch}"
    tree, tip = _tree(repo, base, patch), base
    published = _git(repo, "ls-remote", "origin", f"refs/heads/{branch}").split("\t")[0]
    if published:
        _git(repo, "fetch", "-q", "--no-tags", "origin", f"+refs/heads/{branch}:{_BRANCH}")
        find = ("log", "-1", "--topo-order", "--format=%H", "--fixed-strings", f"--grep={ours}")
        tip = _git(repo, *find, "--committer=kband@localhost", f"{base}..{published}")
        if not tip:
            raise Refused(
                "La rama del PR ha cambiado en GitHub y ya no tiene los cambios de este hilo."
                " Descarta la copia y empieza otra."
            )
    if _tree_of(repo, tip) == tree:
        if not published:
            raise Refused("No hay cambios que proponer.")
        commit = published
        if published != tip and _with(repo, published, base, tree) != _tree_of(repo, published):
            raise Refused(
                "No hay nada nuevo que añadir, y alguien ha cambiado después lo mismo en el PR."
                " Míralo en GitHub."
            )
    else:
        commit = _git(repo, "commit-tree", tree, "-p", tip, "-m", title, "-m", ours)
        if published and published != tip:
            commit = _joined(repo, published, tip, commit)
    _git(repo, "update-ref", f"refs/heads/{branch}", commit)


def _joined(repo: Path, published: str, tip: str, commit: str) -> str:
    """Only what is new since the last proposal: the rest of the branch is not ours to undo."""
    tree = _with(repo, published, tip, commit)
    if not tree:
        raise Refused(
            "Alguien ha cambiado lo mismo en el PR desde GitHub, y kband no elige por ti. Fusiona"
            " o cierra ese PR, y descarta la copia para seguir desde lo que haya."
        )
    said = "Une los cambios del chat con los del PR"
    return _git(repo, "commit-tree", tree, "-p", published, "-p", commit, "-m", said)


def _with(repo: Path, published: str, before: str, after: str) -> str:
    """What a branch would be with what has changed between those two, or nothing if it clashes.

    As when joining branches, and not by the lines around, which may be the same elsewhere. It is
    done by hand because git 2.34, that of the server, only does it in a folder with the files.
    """
    with tempfile.TemporaryDirectory() as folder:
        index = f"{folder}/index"
        trees = (before, published, after)
        try:
            _git(repo, "read-tree", "-i", "-m", "--aggressive", *trees, index=index)
            left: dict[str, dict[str, tuple[str, str]]] = {}
            for entry in _raw(repo, "ls-files", "-uz", index=index).split(b"\0")[:-1]:
                about, _, name = os.fsdecode(entry).partition("\t")
                mode, blob, stage = about.split()
                left.setdefault(name, {})[stage] = mode, blob
            for name, sides in left.items():
                if set(sides) != {"1", "2", "3"} or any(m[:3] != "100" for m, _ in sides.values()):
                    return ""  # Taken away in one place and changed in the other, or a link.
                blob = _merged(repo, folder, [sides[stage][1] for stage in "213"])
                was, here, there = (sides[stage][0] for stage in "123")
                info = f"{there if here == was else here},{blob},{name}"
                _git(repo, "update-index", "--cacheinfo", info, index=index)
            return _git(repo, "write-tree", index=index)
        except Refused:
            return ""


def _merged(repo: Path, folder: str, blobs: list[str]) -> str:
    """The text of the first one with what changes from the second to the third. Refused if not."""
    files = [f"{folder}/{number}" for number in range(3)]
    for file, blob in zip(files, blobs, strict=True):
        Path(file).write_bytes(_raw(repo, "cat-file", "blob", blob))
    text = _raw(repo, "merge-file", "-p", *files)
    return _git(repo, "hash-object", "-w", "--stdin", given=text)


def _tree_of(repo: Path, commit: str) -> str:
    return _git(repo, "rev-parse", f"{commit}^{{tree}}")


def build_deliver_router(
    link: ChatLink | None,
    authenticate: Callable[..., Any],
    repos: Callable[[], dict[str, Path]],
) -> APIRouter:
    router = APIRouter(prefix="/api/chat", dependencies=[Depends(authenticate)])
    one = threading.Lock()

    @router.post("/threads/{thread_id}/deliver")
    def deliver(thread_id: ThreadId, body: _Accepted) -> dict[str, str]:
        if link is None:
            raise HTTPException(404, "No existe.")
        found = ask_service(link, "GET", f"threads/{thread_id}/patch")
        patch = base64.b64decode(found["patch"])
        if hashlib.sha256(patch).hexdigest() != body.mark:
            raise HTTPException(409, "Los cambios ya no son los que has visto. Revísalos otra vez.")
        alias = ask_service(link, "GET", f"threads/{thread_id}?limit=1")["thread"]["repo"]
        repo = repos().get(alias)
        if repo is None:
            raise HTTPException(409, f"kband no tiene el repositorio «{alias}».")
        title = " ".join(body.title.split()) or "Cambios desde el chat"
        text = f"Cambios hechos por un agente desde el chat de kband.\n\nHilo: `{thread_id}`"
        branch = f"factory/chat-{found['copy_id'][:16]}"
        try:
            with one:
                url = propose(repo, branch, found["base"], patch, title, text)
        except Refused as exc:
            raise HTTPException(409, str(exc)) from exc
        except PrDeliveryError as exc:
            log.warning("the changes of a chat could not be proposed: %s", exc)
            raise HTTPException(
                409, "GitHub no ha aceptado los cambios. Comprueba el acceso de kband a GitHub."
            ) from exc
        try:
            told = {"copy_id": found["copy_id"], "url": url}
            ask_service(link, "POST", f"threads/{thread_id}/delivered", told)
        except HTTPException:
            # The pull request is there all the same. Asked for again, it is the same one.
            log.warning("the chat does not know of a pull request")
        return {"url": url}

    return router
