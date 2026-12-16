"""Non-privileged part of kband delivery. Install alongside promote.py on the VPS."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

HOME = Path.home()
BASE = HOME / "kband"
RELEASES = BASE / "releases"
CURRENT = BASE / "current"
PROJECT = "Carloscg02/compass-factory"
REPO = HOME / "repos/compass-factory"
DB = HOME / "data/factory.db"
UV = HOME / ".local/bin/uv"
SHA = re.compile("[0-9a-f]{40}")


def run(*args, cwd=REPO, github=False, timeout=180):
    # Only the GitHub CLI needs the service's GitHub configuration.
    env = {
        "HOME": str(HOME),
        "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "GIT_TERMINAL_PROMPT": "0",
        "LANG": "C.UTF-8",
    }
    if github:
        for key in ("GH_TOKEN", "GITHUB_TOKEN"):
            if key in os.environ:
                env[key] = os.environ[key]
    return subprocess.check_output(args, cwd=cwd, env=env, text=True, timeout=timeout).strip()


def busy():
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as db:
        return bool(db.execute("SELECT 1 FROM tasks WHERE status='RUNNING' LIMIT 1").fetchone())


def backup(sha):
    path = BASE / "snapshots"
    path.mkdir(exist_ok=True)
    file = path / f"{sha}-{time.time_ns()}.db"
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as db, sqlite3.connect(file) as copy:
        db.backup(copy)
        if copy.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError("SQLite backup failed")


def head():
    sha = run("git", "ls-remote", "--exit-code", "origin", "refs/heads/master").split()[0]
    if not SHA.fullmatch(sha):
        raise ValueError("Invalid origin/master")
    return sha


def approved(runs, sha):
    for item in runs:
        if (
            item["head_sha"] == sha
            and item["event"] == "push"
            and item["head_branch"] == "master"
            and item["head_repository"]["full_name"] == PROJECT
        ):
            if item["status"] == "completed" and item["conclusion"] == "success":
                return str(int(item["id"]))
            break
    return None


def unpack(package, dest, sha):
    bundle = package / "web.tgz"
    digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
    if (package / "web.sha256").read_text().split() != [digest, "web.tgz"]:
        raise ValueError("Bundle digest mismatch")
    with tarfile.open(bundle, "r:gz") as archive:
        if not all(m.isfile() or m.isdir() for m in archive):
            raise ValueError("Unexpected entry in UI package")
        archive.extractall(dest, filter="data")
    if (dest / "revision.txt").read_text().strip() != sha or not (dest / "index.html").is_file():
        raise ValueError("Wrong or incomplete UI package")
    if not list((dest / "assets").glob("index-*.js")):
        raise ValueError("Missing application entry point")


def prepare(sha, run_id):
    dest = RELEASES / sha
    if (dest / ".ready").is_file():
        return
    if dest.exists():
        # An interrupted build can only be retried in an unpublished directory.
        if dest.resolve() == CURRENT.resolve() or dest.is_symlink():
            raise ValueError("Refusing to overwrite an active release")
        dest.rename(BASE / f"incomplete-{sha}-{time.time_ns()}")
    run("git", "fetch", "--quiet", "origin", "master")
    if run("git", "rev-parse", "FETCH_HEAD") != sha:
        raise RuntimeError("Master advanced while preparing deployment")
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        package = Path(tmp)
        run(
            "gh",
            "run",
            "download",
            run_id,
            "-R",
            PROJECT,
            "-n",
            f"kband-ui-{sha}",
            "-D",
            tmp,
            github=True,
        )
        dest.mkdir()
        run("git", "archive", "-o", str(package / "src.tar"), sha)
        # GNU tar preserves the tracked relative symlinks used by Compass Harness.
        run("tar", "-xf", package / "src.tar", "-C", dest)
        unpack(package, dest / "web/dist", sha)
    record_assets(dest)
    venv = dest / ".venv"
    run(UV, "venv", "--python", sys.executable, venv, cwd=dest)
    run(UV, "pip", "install", "--python", venv / "bin/python", "-e", f"{dest}[web]", cwd=dest)
    run(venv / "bin/factory", "--help", cwd=dest)
    run(
        venv / "bin/factory",
        "config",
        "--repo",
        HOME / "repos/sandbox",
        "--global-config",
        HOME / "factory.yaml",
        cwd=dest,
    )
    (dest / ".ready").write_text(run_id)


def sync(sha):
    if run("git", "branch", "--show-current") != "master" or run(
        "git", "status", "--porcelain", "--untracked-files=normal"
    ):
        print("Working clone left untouched (local changes or other branch)")
        return
    run("git", "merge", "--quiet", "--ff-only", sha)
    if run("git", "rev-parse", "HEAD") != sha:
        raise RuntimeError("Local master is not at the approved revision")
    backlog_md = REPO / "docs/brain/backlog.md"
    factory_bin = CURRENT / ".venv/bin/factory"
    global_cfg = HOME / "factory.yaml"
    if backlog_md.is_file() and DB.is_file() and factory_bin.is_file():
        cmd = [str(factory_bin), "backlog", "import", "--repo", str(REPO), "--db", str(DB)]
        if global_cfg.is_file():
            cmd.extend(["--global-config", str(global_cfg)])
        try:
            print(run(*cmd, cwd=REPO))
        except Exception as exc:
            print(f"Backlog refresh skipped: {exc}")


def switch(sha):
    target = RELEASES / sha
    if not (target / ".ready").is_file():
        raise ValueError("Unprepared release")
    link = BASE / f".next-{time.time_ns()}"
    link.symlink_to(target)
    link.replace(CURRENT)


def record_assets(release):
    dist = release / "web/dist"
    expected = {
        file.relative_to(dist).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in dist.rglob("*")
        if file.is_file()
    }
    (release / ".assets.json").write_text(json.dumps(expected, sort_keys=True))


def observe(sha, url):
    def get(path):
        with urlopen(url + "/" + quote(path), timeout=4) as r:
            if r.status != 200:
                raise RuntimeError("Bad HTTP status")
            return r.read()

    if json.loads(get("api/health")) != {"status": "ok"}:
        raise RuntimeError("Bad health response")
    dist = RELEASES / sha / "web/dist"
    if sha == "legacy":
        if get("") != (dist / "index.html").read_bytes():
            raise RuntimeError("Legacy UI did not return")
        return
    if get("revision.txt").decode().strip() != sha:
        raise RuntimeError("Stale deployment")
    if get("") != (dist / "index.html").read_bytes():
        raise RuntimeError("Wrong web entry page")
    expected = json.loads((RELEASES / sha / ".assets.json").read_text())
    for name, digest in expected.items():
        if hashlib.sha256(get(name)).hexdigest() != digest:
            raise RuntimeError(f"Wrong asset: {name}")


def ready(sha):
    if busy() or head() != sha:
        return False
    return True


def main(action, *args):
    if action == "poll":
        sha = head()
        if sha == CURRENT.resolve(strict=True).name or busy():
            return
        runs = json.loads(
            run(
                "gh",
                "api",
                f"repos/{PROJECT}/actions/workflows/deploy.yml/runs?branch=master&event=push&head_sha={sha}",
                github=True,
            )
        )["workflow_runs"]
        run_id = approved(runs, sha)
        if run_id:
            prepare(sha, run_id)
            print(sha)
        return
    sha = args[0]
    if not SHA.fullmatch(sha) and sha != "legacy":
        raise ValueError("Invalid revision")
    if action == "check":
        observe(sha, args[1])
    elif action == "backup":
        backup(sha)
    elif action == "switch":
        switch(sha)
    elif action == "ready":
        print("ready" if ready(sha) else "defer")
    elif action == "sync":
        sync(sha)
    else:
        raise ValueError(action)


if __name__ == "__main__":
    main(*sys.argv[1:])
