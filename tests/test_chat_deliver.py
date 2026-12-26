"""The changes of a chat become a pull request, when the person says so (spec 57)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException
from support.chat import chat_world, demo_repo, git, wait_idle

from compass_factory.adapters import chat_deliver, chat_work
from compass_factory.adapters.chat_deliver import Refused, propose

pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bwrap")

BRANCH = "factory/chat-0123456789abcdef"
GH = Path(__file__).parent / "support" / "fake_gh.py"


@pytest.fixture
def github(tmp_path: Path, monkeypatch):
    """What it was asked for, with its state in a folder."""
    monkeypatch.setattr(chat_work, "MIN_FREE", 1024**2)
    folder = tmp_path / "gh"
    folder.mkdir()
    shutil.copy(GH, folder / "gh")
    (folder / "gh").chmod(0o755)
    monkeypatch.setenv("FAKE_GH", str(folder))
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    return folder


def asked(github: Path) -> list[list[str]]:
    path = github / "asked"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def patch_of(repo: Path, change) -> bytes:
    """The patch of doing that in another place."""
    place = repo.parent / uuid.uuid4().hex
    git(repo.parent, "clone", "-q", str(repo), str(place))
    change(place)
    git(place, "add", "-A")
    argv = ["git", "-C", str(place), "diff", "--cached", "--binary", "HEAD"]
    return subprocess.run(argv, check=True, capture_output=True).stdout


def write(name: str, text: str):
    return lambda place: (place / name).write_text(text)


def snapshot(repo: Path) -> tuple[str, ...]:
    """What the factory finds when it goes on working in the repository."""
    return (
        git(repo, "status", "--porcelain", "--branch"),
        git(repo, "for-each-ref", "refs/heads", "refs/tags", "refs/stash"),
        git(repo, "worktree", "list"),
        (repo / ".git/HEAD").read_text(),
    )


# -- the whole way, from the page to the pull request -------------------------------------------


def test_what_was_seen_goes_to_a_pull_request_and_nothing_is_merged(tmp_path, monkeypatch, github):
    repo = demo_repo(tmp_path)
    (repo / "a-medias.txt").write_text("de la fábrica")
    with chat_world(tmp_path, monkeypatch) as world:
        http, prefix = world.http, "/api/chat"
        start = git(repo, "rev-parse", "HEAD")
        git(repo, "push", "-q", "origin", "HEAD:master")
        body = {"agent": "fake", "repo": "demo", "text": "trabaja uno", "works": True}
        body["client_id"] = uuid.uuid4().hex
        tid = http.post(f"{prefix}/threads", json=body).json()["id"]
        wait_idle(http, prefix, tid)
        before, place = snapshot(repo), f"{prefix}/threads/{tid}"
        seen = http.get(f"{place}/changes").json()

        accepted = {"mark": seen["mark"], "title": "  Añade\n el saludo "}
        made = http.post(f"{place}/deliver", json=accepted)
        assert made.json() == {"url": "https://github.com/alguien/demo/pull/7"}, made.text
        page = http.get(place).json()
        assert page["thread"]["work"] == {"copy": True, "pr": made.json()["url"]}
        assert snapshot(repo) == before

        origin = tmp_path / "origin.git"
        branch = git(origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/factory")
        assert branch.startswith("factory/chat-") and "\n" not in branch
        assert git(origin, "show", f"{branch}:nuevo.py") == "print('uno')"
        assert git(origin, "log", "-1", "--format=%s|%an|%P", branch) == (
            f"Añade el saludo|kband|{start}"
        )
        assert git(origin, "rev-parse", "master") == start
        create = next(args for args in asked(github) if args[:2] == ["pr", "create"])
        assert create[create.index("--base") + 1] == "master" and "--draft" not in create
        assert not any("merge" in args for args in asked(github))

        # The agent goes on, and only what is on the screen is accepted.
        again = {"client_id": uuid.uuid4().hex, "text": "trabaja dos"}
        http.post(f"{place}/messages", json=again)
        wait_idle(http, prefix, tid)
        stale = http.post(f"{place}/deliver", json=accepted)
        assert stale.status_code == 409 and "ya no son los que has visto" in stale.text
        mark = http.get(f"{place}/changes").json()["mark"]
        more = http.post(f"{place}/deliver", json={"mark": mark, "title": "Otra vuelta"})
        assert more.json() == made.json(), more.text
        assert git(origin, "show", f"{branch}:nuevo.py") == "print('dos')"
        assert git(origin, "rev-list", "--count", f"master..{branch}") == "2"
        assert snapshot(repo) == before

        # Once closed there, that copy has nothing else to propose.
        (github / "pr.json").write_text(json.dumps({**made.json(), "state": "MERGED"}))
        closed = http.post(f"{place}/deliver", json={"mark": mark, "title": "Otra vuelta"})
        assert closed.status_code == 409 and "ya está cerrado" in closed.text


def test_who_cannot_accept_and_what_cannot_be_accepted(tmp_path, monkeypatch, github):
    demo_repo(tmp_path)
    with chat_world(tmp_path, monkeypatch) as world:
        http, prefix = world.http, "/api/chat"
        git(tmp_path / "repo", "push", "-q", "origin", "HEAD:master")
        body = {"agent": "fake", "repo": "demo", "text": "hola", "works": True}
        body["client_id"] = uuid.uuid4().hex
        tid = http.post(f"{prefix}/threads", json=body).json()["id"]
        wait_idle(http, prefix, tid)
        place, good = f"{prefix}/threads/{tid}/deliver", {"mark": "0" * 64, "title": "x"}
        assert http.post(place, json=good, headers={"Authorization": "no"}).status_code == 401
        for wrong in ({"mark": "", "title": "x"}, {"mark": "0" * 64, "title": ""}, {}):
            assert http.post(place, json=wrong).status_code == 422
        assert http.post(place, json=good).status_code == 409  # There is nothing.
        assert http.post(place.replace(tid, "0" * 32), json=good).status_code == 404

        again = {"client_id": uuid.uuid4().hex, "text": "trabaja"}
        http.post(f"{prefix}/threads/{tid}/messages", json=again)
        wait_idle(http, prefix, tid)
        good["mark"] = http.get(f"{prefix}/threads/{tid}/changes").json()["mark"]
        (github / "caido").touch()
        refused = http.post(place, json=good)
        assert refused.status_code == 409 and "GitHub no ha aceptado" in refused.text
        assert "SECRETO" not in refused.text
        assert http.get(f"{prefix}/threads/{tid}").json()["thread"]["work"]["pr"] == ""
        # What went wrong is not in the way of trying again.
        (github / "caido").unlink()
        # Nor is it if the chat does not get to know: the pull request is there.
        real = chat_deliver.ask_service

        def deaf(link, method, path, *body):
            if path.endswith("/delivered"):
                raise HTTPException(503, "x")
            return real(link, method, path, *body)

        with monkeypatch.context() as patched:
            patched.setattr(chat_deliver, "ask_service", deaf)
            assert http.post(place, json=good).json()["url"].endswith("/pull/7")
        assert http.post(place, json=good).status_code == 200


# -- what could go wrong with the repository of the factory --------------------------------------


def test_only_from_what_is_already_published(tmp_path, github):
    repo = demo_repo(tmp_path)
    patch = patch_of(repo, write("a.txt", "a\n"))
    git(repo, "commit", "-q", "--allow-empty", "-m", "Solo en este servidor")
    private = git(repo, "rev-parse", "HEAD")
    with pytest.raises(Refused, match="no está en la rama principal"):
        propose(repo, BRANCH, private, patch, "x", "y")
    for base in ("HEAD", "--all", "", "0" * 39):
        with pytest.raises(Refused, match="de qué versión"):
            propose(repo, BRANCH, base, patch, "x", "y")
    assert not git(tmp_path / "origin.git", "for-each-ref", "refs/heads/factory")


def test_the_branch_that_counts_may_have_another_name_and_be_ahead(tmp_path, github):
    repo = demo_repo(tmp_path)
    origin, base = tmp_path / "origin.git", git(repo, "rev-parse", "HEAD")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/trunk")
    git(origin, "symbolic-ref", "HEAD", "refs/heads/trunk")
    git(repo, "commit", "-q", "--allow-empty", "-m", "Otra persona")
    git(repo, "push", "-q", "origin", "HEAD:trunk")
    git(repo, "reset", "-q", "--hard", base)
    before = snapshot(repo)
    assert propose(repo, BRANCH, base, patch_of(repo, write("a.txt", "a\n")), "x", "y")
    assert snapshot(repo) == before
    create = next(args for args in asked(github) if args[:2] == ["pr", "create"])
    assert create[create.index("--base") + 1] == "trunk"


def test_nothing_that_comes_in_the_changes_runs_or_leaves_its_place(tmp_path, github):
    repo = demo_repo(tmp_path)
    base, trap = git(repo, "rev-parse", "HEAD"), tmp_path / "trampa"
    git(repo, "config", "filter.x.clean", f"touch {trap}")
    git(repo, "config", "filter.x.smudge", f"touch {trap}")

    def change(place: Path) -> None:
        (place / ".gitattributes").write_text("* filter=x\n")
        (place / "enlace").symlink_to("/etc/passwd")
        (place / "README.md").unlink()

    assert propose(repo, BRANCH, base, patch_of(repo, change), "x", "y")
    files = git(tmp_path / "origin.git", "ls-tree", "-r", "--name-only", BRANCH).splitlines()
    assert files == [".gitattributes", ".gitignore", "enlace"]
    assert not trap.exists() and (repo / "README.md").exists() and not (repo / "enlace").exists()

    def new(path: str) -> bytes:
        head = f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
        return f"{head}@@ -0,0 +1 @@\n+x\n".encode()

    for path in ("../fuera", ".git/hooks/pre-push", "/tmp/fuera", "a/../../fuera"):
        with pytest.raises(Refused):
            propose(repo, BRANCH[:-1] + "0", base, new(path), "x", "y")
    link = b"diff --git a/m b/m\nnew file mode 160000\n--- /dev/null\n+++ b/m\n@@ -0,0 +1 @@\n"
    with pytest.raises(Refused, match="otro repositorio"):
        propose(repo, BRANCH, base, link + f"+Subproject commit {base}\n".encode(), "x", "y")
    with pytest.raises(Refused, match="No hay cambios"):
        propose(repo, BRANCH[:-1] + "1", base, b"", "x", "y")


def test_what_others_added_to_the_pull_request_is_kept(tmp_path, github):
    repo = demo_repo(tmp_path)
    base, origin = git(repo, "rev-parse", "HEAD"), tmp_path / "origin.git"
    propose(repo, BRANCH, base, patch_of(repo, write("a.txt", "a\n")), "Uno", "y")
    other = tmp_path / "otra"
    git(tmp_path, "clone", "-q", "-b", BRANCH, str(origin), str(other))
    git(other, "branch", "-q", "master", "origin/master")

    def add(name: str, text: str, branch: str = BRANCH) -> None:
        git(other, "checkout", "-q", branch)
        git(other, "pull", "-q", "origin", branch)
        (other / name).write_text(text)
        git(other, "add", ".")
        git(other, "commit", "-q", "-m", name)
        git(other, "push", "-q", "origin", branch)

    def there() -> dict[str, str]:
        names = git(origin, "ls-tree", "--name-only", BRANCH).split()
        return {
            n: git(origin, "show", f"{BRANCH}:{n}") for n in names if n.endswith((".txt", "py"))
        }

    # Somebody corrects something by hand and, with the main branch ahead, presses «Update branch».
    add("mano.txt", "a mano\n")
    add("importante.py", "x = 1\n", "master")
    git(other, "checkout", "-q", BRANCH)
    git(other, "merge", "-q", "--no-edit", "master")
    git(other, "push", "-q", "origin", BRANCH)
    kept = {"mano.txt": "a mano", "importante.py": "x = 1"}

    # As many times as it takes: neither the first proposal after that, nor those that follow.
    for text in ("b", "c", "d"):
        propose(repo, BRANCH, base, patch_of(repo, write("a.txt", f"{text}\n")), text, "y")
        assert there() == {"a.txt": text, **kept}
        assert git(origin, "diff", "--name-only", f"master...{BRANCH}").split() == [
            "a.txt",
            "mano.txt",
        ]
    add("mas.txt", "más\n")
    propose(repo, BRANCH, base, patch_of(repo, write("b.txt", "b\n")), "Otro", "y")
    assert there() == {"b.txt": "b", "mas.txt": "más", **kept}  # The agent took a.txt away.

    # The same thing in both places: whoever knows has to choose.
    add("b.txt", "de otra persona\n")
    tip = git(origin, "rev-parse", BRANCH)
    with pytest.raises(Refused, match="lo mismo en el PR"):
        propose(repo, BRANCH, base, patch_of(repo, write("b.txt", "c\n")), "x", "y")
    assert git(origin, "rev-parse", BRANCH) == tip
    # Nor is it guessed when what was proposed is no longer there.
    git(other, "push", "-q", "--force", "origin", f"master:{BRANCH}")
    with pytest.raises(Refused, match="ya no tiene los cambios"):
        propose(repo, BRANCH, base, patch_of(repo, write("b.txt", "c\n")), "x", "y")


def test_among_equal_pieces_it_changes_the_one_that_was_seen(tmp_path, github):
    repo = demo_repo(tmp_path)
    piece = "- uses: x\n  with:\n    a: 1\n    b: 2\n    c: 3\n"
    pieces = [piece] * 9
    (repo / "x.yml").write_text("".join(pieces))
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "piezas")
    git(repo, "push", "-q", "origin", "HEAD:master")
    base, origin = git(repo, "rev-parse", "HEAD"), tmp_path / "origin.git"
    propose(repo, BRANCH, base, patch_of(repo, write("a.txt", "a\n")), "Uno", "y")
    other = tmp_path / "otra"
    git(tmp_path, "clone", "-q", "-b", BRANCH, str(origin), str(other))
    more = [piece.replace("x", "nueva")] * 2
    (other / "x.yml").write_text("".join(more + pieces))
    git(other, "commit", "-qam", "Dos más")
    git(other, "push", "-q", "origin", BRANCH)

    pieces[4] = piece.replace("b: 2", "b: 9")

    def change(place: Path) -> None:
        write("a.txt", "a\n")(place)
        write("x.yml", "".join(pieces))(place)

    propose(repo, BRANCH, base, patch_of(repo, change), "Dos", "y")
    assert git(origin, "show", f"{BRANCH}:x.yml") == "".join(more + pieces).strip()


def test_the_same_change_made_by_two_and_one_that_was_undone(tmp_path, github):
    repo = demo_repo(tmp_path)
    base, origin = git(repo, "rev-parse", "HEAD"), tmp_path / "origin.git"
    propose(repo, BRANCH, base, patch_of(repo, write("a.txt", "a\n")), "Uno", "y")
    other = tmp_path / "otra"
    git(tmp_path, "clone", "-q", "-b", BRANCH, str(origin), str(other))

    def there(name: str, text: str) -> None:
        git(other, "pull", "-q", "origin", BRANCH)
        (other / name).write_text(text)
        git(other, "add", ".")
        git(other, "commit", "-q", "-m", name)
        git(other, "push", "-q", "origin", BRANCH)

    there("a.txt", "b\n")
    there("igual.txt", "igual\n")

    def change(place: Path) -> None:
        write("a.txt", "b\n")(place)
        write("igual.txt", "igual\n")(place)

    propose(repo, BRANCH, base, patch_of(repo, change), "Dos", "y")
    assert git(origin, "show", f"{BRANCH}:a.txt") == "b"
    # Something else that others add does not get in the way of asking for the same again.
    there("otro.txt", "x\n")
    propose(repo, BRANCH, base, patch_of(repo, change), "Tres", "y")
    # But it is not said to be there when somebody has taken it away.
    there("a.txt", "deshecho\n")
    with pytest.raises(Refused, match="No hay nada nuevo"):
        propose(repo, BRANCH, base, patch_of(repo, change), "Cuatro", "y")
    assert git(origin, "show", f"{BRANCH}:a.txt") == "deshecho"


def test_what_can_and_cannot_be_joined(tmp_path, github):
    """Each file changed at once in the pull request and in the copy."""
    repo = demo_repo(tmp_path)
    names = ("lejos ñ.txt", "modo.sh", "borrado.txt", "binario", "enlace")
    lines = "".join(f"{n}\n" for n in range(20))
    for name in names[:-1]:
        (repo / name).write_text(lines)
    (repo / "enlace").symlink_to("uno")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "archivos")
    git(repo, "push", "-q", "origin", "HEAD:master")
    base, origin = git(repo, "rev-parse", "HEAD"), tmp_path / "origin.git"

    def edit(name: str, side: str, place: Path) -> None:
        file = place / name
        if name == "borrado.txt" and side == "copia":
            file.unlink()
        elif name == "binario":
            file.write_bytes(b"\0" + side.encode())
        elif name == "enlace":
            file.unlink()
            file.symlink_to(side)
        else:
            old = "1\n" if side == "pr" else "18\n"
            file.write_text(lines.replace(f"\n{old}", f"\n{side}\n", 1))
            if name == "modo.sh" and side == "copia":
                file.chmod(0o755)

    for number, name in enumerate(names):
        branch = f"factory/chat-{number:016d}"
        (github / "pr.json").unlink(missing_ok=True)
        propose(repo, branch, base, patch_of(repo, write("a.txt", "a\n")), "Uno", "y")
        other = tmp_path / f"otra{number}"
        git(tmp_path, "clone", "-q", "-b", branch, str(origin), str(other))
        edit(name, "pr", other)
        git(other, "commit", "-qam", "Otra persona")
        git(other, "push", "-q", "origin", branch)
        tip = git(origin, "rev-parse", branch)

        def change(place: Path, name: str = name) -> None:
            write("a.txt", "a\n")(place)
            edit(name, "copia", place)

        patch = patch_of(repo, change)
        if number < 2:
            propose(repo, branch, base, patch, "Dos", "y")
            wanted = lines.replace("\n1\n", "\npr\n", 1).replace("\n18\n", "\ncopia\n", 1)
            assert git(origin, "show", f"{branch}:{name}") == wanted.strip()
            mode = git(origin, "ls-tree", branch, "--", name).split()[0]
            assert mode == ("100755" if name == "modo.sh" else "100644")
        else:
            with pytest.raises(Refused, match="lo mismo en el PR"):
                propose(repo, branch, base, patch, "Dos", "y")
            assert git(origin, "rev-parse", branch) == tip


def test_nothing_is_left_among_the_branches_of_the_factory(tmp_path, github):
    repo = demo_repo(tmp_path)
    base, origin = git(repo, "rev-parse", "HEAD"), tmp_path / "origin.git"
    before, config = git(repo, "for-each-ref"), (repo / ".git/config").read_text()
    propose(repo, BRANCH, base, patch_of(repo, write("a.txt", "a\n")), "Uno", "y")
    propose(repo, BRANCH, base, patch_of(repo, write("a.txt", "b\n")), "Dos", "y")
    # Asked for twice, it is done once.
    propose(repo, BRANCH, base, patch_of(repo, write("a.txt", "b\n")), "Tres", "y")
    assert git(origin, "log", "--format=%s", f"{base}..{BRANCH}").splitlines() == ["Dos", "Uno"]
    assert git(repo, "for-each-ref") == before
    assert BRANCH not in config and BRANCH not in (repo / ".git/config").read_text()


def test_without_a_way_to_github_it_is_said(tmp_path, github):
    repo = demo_repo(tmp_path)
    base, patch = git(repo, "rev-parse", "HEAD"), patch_of(repo, write("a.txt", "a\n"))
    git(repo, "remote", "set-url", "origin", str(tmp_path / "no-existe"))
    with pytest.raises(Refused, match="git ls-remote"):
        propose(repo, BRANCH, base, patch, "x", "y")
    git(tmp_path, "init", "-q", "--bare", str(tmp_path / "vacio.git"))
    git(repo, "remote", "set-url", "origin", str(tmp_path / "vacio.git"))
    with pytest.raises(Refused, match="rama principal"):
        propose(repo, BRANCH, base, patch, "x", "y")
